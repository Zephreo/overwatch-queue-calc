"""Async client for the OverFast API (https://overfast-api.tekrop.fr).

A Python port of the player-rank parts of OverfastClient.java from
ow-rank-distribution (https://github.com/Zephreo/ow-rank-distribution):
same endpoints, same rank parsing and similar retry rules.
"""

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, replace
import aiohttp

BASE_URL = 'https://overfast-api.tekrop.fr'
MAX_RETRIES = 5
MIN_REQUEST_INTERVAL = 0.25  # 4 req/s, the same ceiling ow-rank-distribution uses
MAX_BACKOFF = 10.0

# Lowest to highest, matching the Division enum in ow-rank-distribution.
# The API calls champion 'ultimate'; it's renamed when parsed.
DIVISIONS = ('bronze', 'silver', 'gold', 'platinum', 'emerald', 'diamond', 'master', 'grandmaster', 'champion')
TIERS_PER_DIVISION = 5
ROLES = ('tank', 'damage', 'support', 'open')
# The season OverFast gives the 2-2-2 6v6 role queue Competitive mini season (8 December 2026 to
# 4 January 2027). A profile whose last season played is this one shows its 6v6 role queue ranks.
MINI_SEASON_6V6 = 2666

log = logging.getLogger('voice-channel-status.overwatch')


def normalize_battletag(text: str) -> str:
	"""Accepts 'Name#1234' or OverFast's 'Name-1234' and returns 'Name#1234'."""
	text = text.strip()
	if '#' not in text and '-' in text:
		name, _, number = text.rpartition('-')
		return f'{name}#{number}'
	return text

def to_player_id(battletag: str) -> str:
	"""'Name#1234' -> 'Name-1234', the id format OverFast expects. Letter case matters."""
	return battletag.strip().replace('#', '-')


class OverfastError(Exception):
	"""OverFast returned an unexpected error, or kept failing after retries."""

class PlayerNotFound(OverfastError):
	"""No player with that id (BattleTags are case-sensitive)."""

	def __init__(self, player_id: str, retry_after: int | None):
		super().__init__(f"Player '{player_id}' not found")
		self.player_id = player_id
		# OverFast won't re-check Blizzard for this player until this many seconds pass.
		self.retry_after = retry_after


@dataclass(frozen=True)
class Rank:
	division: str  # One of DIVISIONS
	tier: int  # 1-5, lower is better

	@property
	def value(self) -> int:
		"""The rank as a number from 0 (Bronze 5) to 44 (Champion 1), for comparing and averaging."""
		return DIVISIONS.index(self.division) * TIERS_PER_DIVISION + (TIERS_PER_DIVISION - self.tier)

	@classmethod
	def from_value(cls, value: float) -> 'Rank':
		"""The inverse of 'value', rounded to the nearest rank. Handy for turning an average back into a rank."""
		v = int(min(max(value, 0), len(DIVISIONS) * TIERS_PER_DIVISION - 1) + 0.5)
		return cls(DIVISIONS[v // TIERS_PER_DIVISION], TIERS_PER_DIVISION - v % TIERS_PER_DIVISION)

	@classmethod
	def from_name(cls, text: str) -> 'Rank | None':
		"""Parses a rank as written, e.g. 'Emerald 1' or 'emerald1'. None if it isn't a rank."""
		match = re.fullmatch(r'([a-z]+)\s*([1-5])', text.strip().casefold())
		if not match:
			return None
		division = 'champion' if match[1] == 'ultimate' else match[1]
		return cls(division, int(match[2])) if division in DIVISIONS else None

	@classmethod
	def parse(cls, data: dict | None) -> 'Rank | None':
		if not data:
			return None
		division = 'champion' if data['division'] == 'ultimate' else data['division']
		if division not in DIVISIONS:
			log.warning(f"Unknown division '{data['division']}' - skipping")
			return None
		return cls(division, data['tier'])

	def to_data(self) -> dict:
		"""The inverse of parse, in OverFast's format."""
		return {'division': self.division, 'tier': self.tier}

	def __str__(self) -> str:
		return f'{self.division.title()} {self.tier}'

@dataclass(frozen=True)
class PlatformRanks:
	season: int | None  # Last competitive season played on this platform
	tank: Rank | None
	damage: Rank | None
	support: Rank | None
	open: Rank | None

	@classmethod
	def parse(cls, data: dict | None) -> 'PlatformRanks | None':
		if not data:
			return None
		return cls(data.get('season'), *(Rank.parse(data.get(role)) for role in ROLES))

	def to_data(self) -> dict:
		"""The inverse of parse, in OverFast's format."""
		return {'season': self.season, **{role: rank.to_data() if (rank := getattr(self, role)) else None for role in ROLES}}

	def roles(self) -> dict[str, Rank]:
		"""The ranked roles only, keyed by role name."""
		return {role: rank for role in ROLES if (rank := getattr(self, role)) is not None}

@dataclass(frozen=True)
class PlayerSummary:
	player_id: str
	username: str
	avatar: str | None
	pc: PlatformRanks | None  # None if the player doesn't play on PC (or the profile is private)
	console: PlatformRanks | None
	# The last PC ranks seen from a season other than the 6v6 mini season. OverFast only shows the last
	# season played, so while that's the mini season, the role queue (5v5) ranks come from here. Only the
	# bot's cache fills it in (see remembering); OverFast's own summaries never have it.
	pc_role_queue: PlatformRanks | None = None

	@classmethod
	def parse(cls, player_id: str, data: dict) -> 'PlayerSummary':
		competitive = data.get('competitive') or {}
		return cls(
			player_id=player_id,
			username=data['username'],
			avatar=data.get('avatar'),
			pc=PlatformRanks.parse(competitive.get('pc')),
			console=PlatformRanks.parse(competitive.get('console')),
			pc_role_queue=PlatformRanks.parse(data.get('pc_role_queue')),
		)

	def to_data(self) -> dict:
		"""The inverse of parse, in OverFast's format (only the parts parse reads)."""
		return {
			'username': self.username,
			'avatar': self.avatar,
			'competitive': {platform: ranks.to_data() if (ranks := getattr(self, platform)) else None for platform in ('pc', 'console')},
			'pc_role_queue': self.pc_role_queue.to_data() if self.pc_role_queue else None,
		}

	@property
	def in_mini_season(self) -> bool:
		"""Whether the PC profile's last season played is the 6v6 mini season, so its tank, damage and
		support ranks are 6v6 role queue ranks."""
		return bool(self.pc and self.pc.season == MINI_SEASON_6V6)

	@property
	def role_queue_season(self) -> int | None:
		"""The PC season the role queue (5v5) ranks from pc_ranks() come from."""
		if self.in_mini_season:
			return self.pc_role_queue.season if self.pc_role_queue else None
		return self.pc.season if self.pc else None

	def remembering(self, earlier: 'PlayerSummary | None') -> 'PlayerSummary':
		"""This summary, keeping an earlier one's role queue ranks for while this one only shows the 6v6 mini season's."""
		if not self.in_mini_season or earlier is None:
			return self
		kept = earlier.pc_role_queue if earlier.in_mini_season else earlier.pc
		return replace(self, pc_role_queue=kept) if kept else self

	def pc_ranks(self, queue: str = 'role') -> dict[str, Rank]:
		"""The ranked PC roles, keyed by role name. Open queue's rank is always OverFast's. The tank,
		damage and support ranks are role queue's (5v5) for queue 'role', the 6v6 mini season's for 'role6'
		(none unless the profile's last season played is the mini season)."""
		if not self.pc:
			return {}
		shown = self.pc.roles()
		if queue == 'role6':
			return shown if self.in_mini_season else {role: rank for role, rank in shown.items() if role == 'open'}
		if not self.in_mini_season:
			return shown
		role_queue = self.pc_role_queue.roles() if self.pc_role_queue else {}
		return {role: rank for role in ROLES if (rank := shown.get(role) if role == 'open' else role_queue.get(role))}

	def has_ranks(self) -> bool:
		"""Whether any role is ranked, on PC or console."""
		return any(ranks and ranks.roles() for ranks in (self.pc, self.console))

@dataclass(frozen=True)
class SearchResult:
	player_id: str
	name: str
	is_public: bool | None


class OverfastClient:
	"""Fetches player data from OverFast. Requests are spaced out and retried on rate limits."""

	def __init__(self, session: aiohttp.ClientSession):
		self._session = session
		self._lock = asyncio.Lock()
		self._last_request = 0.0

	async def get_player_summary(self, player_id: str) -> PlayerSummary:
		"""Name, avatar and competitive ranks. OverFast caches this for 10 minutes."""
		return PlayerSummary.parse(player_id, await self._get(f'/players/{player_id}/summary', player_id=player_id))

	async def search_players(self, name: str, limit: int = 20, offset: int = 0) -> list[SearchResult]:
		"""Finds players by name or BattleTag."""
		data = await self._get('/players', params={'name': name, 'limit': limit, 'offset': offset})
		return [SearchResult(r['player_id'], r['name'], r.get('is_public')) for r in data['results']]

	async def _throttle(self) -> None:
		async with self._lock:
			wait = self._last_request + MIN_REQUEST_INTERVAL - time.monotonic()
			if wait > 0:
				await asyncio.sleep(wait)
			self._last_request = time.monotonic()

	async def _get(self, path: str, params: dict | None = None, player_id: str | None = None) -> dict:
		backoff = 1.0
		for attempt in range(1, MAX_RETRIES + 1):
			await self._throttle()
			try:
				async with self._session.get(BASE_URL + path, params=params) as resp:
					status = resp.status
					retry_after = resp.headers.get('Retry-After')
					text = await resp.text()
			except (aiohttp.ClientError, asyncio.TimeoutError) as e:
				log.warning(f"OverFast request {path} failed on attempt {attempt}/{MAX_RETRIES}: {e!r}")
				await asyncio.sleep(backoff)
				backoff = min(backoff * 2, MAX_BACKOFF)
				continue

			try:
				data = json.loads(text)
			except ValueError:
				data = None

			if status == 200:
				# OverFast sometimes answers 200 with an error 'detail' body; treat it as transient.
				if isinstance(data, dict) and 'detail' not in data:
					return data
				log.warning(f"OverFast soft error for {path} on attempt {attempt}/{MAX_RETRIES}: {text[:200]}")
				delay = backoff
			elif status == 404 and player_id is not None:
				# The first miss nests the details under 'error' (what the Java fetcher reads);
				# cached repeats return them flat.
				body = data if isinstance(data, dict) else {}
				if isinstance(body.get('error'), dict):
					body = body['error']
				raise PlayerNotFound(player_id, body.get('retry_after'))
			elif status in (429, 503):
				# Rate limited by OverFast (429) or by Blizzard (503). Unlike the Java fetcher this
				# uses up a retry, since a Discord command can't wait indefinitely.
				try:
					delay = float(retry_after) if retry_after else backoff
				except ValueError:
					delay = backoff
				log.warning(f"OverFast HTTP {status} for {path} on attempt {attempt}/{MAX_RETRIES} - waiting {delay}s")
			elif status >= 500:
				log.warning(f"OverFast HTTP {status} for {path} on attempt {attempt}/{MAX_RETRIES}")
				delay = backoff
			else:
				raise OverfastError(f"OverFast HTTP {status} for {path}: {text[:200]}")

			await asyncio.sleep(delay)
			backoff = min(backoff * 2, MAX_BACKOFF)

		raise OverfastError(f"OverFast kept failing for {path} after {MAX_RETRIES} attempts")
