"""What this extension keeps on disk, in its own folder:

- config.json: per-user settings. Separate from the host's config.json on purpose: users are
  keyed by Discord user id across every guild (the host stores members per guild), and the host
  doesn't need to know this extension exists.
- cache.json: the last OverFast summary seen for each BattleTag, to reuse for a while and to fall
  back on when OverFast can't provide one. While a profile's last season played is the 6v6 mini
  season, it also keeps the role queue ranks seen before it (PlayerSummary.pc_role_queue), so
  deleting it then loses those until the account plays a normal season again.
"""

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict
from typing_extensions import NotRequired
from .overfast import PlayerSummary, Rank

CONFIG_FILE = Path(__file__).resolve().parent / 'config.json'
CACHE_FILE = Path(__file__).resolve().parent / 'cache.json'
FRESH_FOR = 30 * 60  # Seconds a cached summary is used without asking OverFast again

class RankData(TypedDict):
	division: str
	tier: int

class OverrideData(TypedDict):
	rank: RankData
	baseline: RankData | None

class UserData(TypedDict):
	battletags: list[str]  # 'Name#1234', as the user typed it (letter case matters to OverFast)
	player_ids: NotRequired[dict[str, str]]  # BattleTag -> its exact Blizzard player ID (see blizzard.py)
	overrides: NotRequired[dict[str, dict[str, OverrideData]]]  # BattleTag -> role -> override

class ConfigFile(TypedDict):
	users: dict[str, UserData]  # Keyed by Discord user id

class CacheEntry(TypedDict):
	fetched_at: float  # Unix time
	player_id: str
	data: dict  # PlayerSummary.to_data()

@dataclass(frozen=True)
class RankOverride:
	"""A rank set by hand for one account and role, used instead of OverFast's."""
	rank: Rank
	baseline: Rank | None  # OverFast's rank when the override was set, None if it had none

	def applies(self, current: Rank | None) -> bool:
		"""Whether to still use the override, given OverFast's current rank (None if not found or unranked).

		It lasts until OverFast shows a rank other than the baseline. OverFast having
		no rank never ends it, so it also covers private and missing accounts. When OverFast
		can't see an account it saw before, its cached ranks count as OverFast's (see SummaryCache).
		"""
		return current is None or current == self.baseline

@dataclass(frozen=True)
class CachedSummary:
	summary: PlayerSummary
	fetched_at: float  # Unix time

	@property
	def fresh(self) -> bool:
		"""Whether it's recent enough to use without asking OverFast."""
		return time.time() - self.fetched_at < FRESH_FOR

class JsonFile:
	"""A JSON file loaded into memory, written back with save()."""

	def __init__(self, path: Path, default: dict):
		self._path = path
		try:
			with open(path, 'r', encoding='utf-8') as f:
				self._data = json.load(f)
		except FileNotFoundError:
			self._data = default

	def save(self) -> None:
		"""Writes to a temp file then swaps it in, so a crash mid-write can't corrupt the file."""
		tmp = self._path.with_suffix('.json.tmp')
		with open(tmp, 'w', encoding='utf-8') as f:
			json.dump(self._data, f, indent=2)
		os.replace(tmp, self._path)

class Config(JsonFile):
	"""Linked Overwatch accounts per Discord user, and their rank overrides. Stored to disk."""
	_data: ConfigFile

	def __init__(self):
		super().__init__(CONFIG_FILE, ConfigFile(users={}))

	def get_battletags(self, user_id: int) -> list[str]:
		user = self._data['users'].get(str(user_id))
		return list(user['battletags']) if user else []

	def find_battletag(self, user_id: int, battletag: str) -> str | None:
		"""The user's linked BattleTag matching this one (ignoring case), as it was stored."""
		return next((tag for tag in self.get_battletags(user_id) if tag.casefold() == battletag.casefold()), None)

	def get_player_id(self, user_id: int, battletag: str) -> str | None:
		"""The exact Blizzard player ID stored for a linked BattleTag, if it's been looked up."""
		user = self._data['users'].get(str(user_id))
		return user.get('player_ids', {}).get(battletag) if user else None

	def set_player_id(self, user_id: int, battletag: str, player_id: str) -> None:
		"""Stores the exact Blizzard player ID for one of the user's linked BattleTags."""
		self._data['users'][str(user_id)].setdefault('player_ids', {})[battletag] = player_id
		self.save()

	def add_battletag(self, user_id: int, battletag: str) -> bool:
		"""Links a BattleTag to a user. Returns False if it was already linked (ignoring case)."""
		tags = self._data['users'].setdefault(str(user_id), UserData(battletags=[]))['battletags']
		if any(t.casefold() == battletag.casefold() for t in tags):
			return False
		tags.append(battletag)
		self.save()
		return True

	def remove_battletag(self, user_id: int, battletag: str) -> str | None:
		"""Unlinks a BattleTag (ignoring case). Returns it as it was stored, or None if it wasn't linked."""
		user = self._data['users'].get(str(user_id))
		if not user:
			return None
		for tag in user['battletags']:
			if tag.casefold() == battletag.casefold():
				user['battletags'].remove(tag)
				for key in ('player_ids', 'overrides'):
					per_tag = user.get(key, {})
					per_tag.pop(tag, None)
					if not per_tag:
						user.pop(key, None)
				if not user['battletags']:
					del self._data['users'][str(user_id)]
				self.save()
				return tag
		return None

	def get_overrides(self, user_id: int, battletag: str) -> dict[str, RankOverride]:
		"""A linked account's rank overrides, keyed by role."""
		user = self._data['users'].get(str(user_id))
		overrides = user.get('overrides', {}).get(battletag, {}) if user else {}
		return {role: RankOverride(Rank.parse(data['rank']), Rank.parse(data['baseline'])) for role, data in overrides.items()}

	def set_override(self, user_id: int, battletag: str, role: str, override: RankOverride) -> None:
		"""Sets the rank to use for one of the user's linked accounts in a role, replacing any earlier one."""
		user = self._data['users'][str(user_id)]
		user.setdefault('overrides', {}).setdefault(battletag, {})[role] = OverrideData(
			rank=override.rank.to_data(),
			baseline=override.baseline.to_data() if override.baseline else None,
		)
		self.save()

	def clear_override(self, user_id: int, battletag: str, role: str) -> bool:
		"""Removes an account's override for a role. Returns False if it didn't have one."""
		user = self._data['users'].get(str(user_id))
		overrides = user.get('overrides', {}) if user else {}
		if role not in overrides.get(battletag, {}):
			return False
		del overrides[battletag][role]
		if not overrides[battletag]:
			del overrides[battletag]
		if not overrides:
			del user['overrides']
		self.save()
		return True

class SummaryCache(JsonFile):
	"""The last OverFast summary seen for each BattleTag (as looked up, letter case matters). Stored to disk."""
	_data: dict[str, CacheEntry]

	def __init__(self):
		super().__init__(CACHE_FILE, {})

	def get(self, battletag: str) -> CachedSummary | None:
		entry = self._data.get(battletag)
		if entry is None:
			return None
		return CachedSummary(PlayerSummary.parse(entry['player_id'], entry['data']), entry['fetched_at'])

	def put(self, battletag: str, summary: PlayerSummary) -> None:
		self._data[battletag] = CacheEntry(fetched_at=time.time(), player_id=summary.player_id, data=summary.to_data())
		self.save()
