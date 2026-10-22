"""Per-user Overwatch settings, kept in this extension's own config.json.

Separate from the host's config.json on purpose: users are keyed by Discord
user id across every guild (the host stores members per guild), and the host
doesn't need to know this extension exists.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict
from typing_extensions import NotRequired
from .overfast import Rank

CONFIG_FILE = Path(__file__).resolve().parent / 'config.json'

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

@dataclass(frozen=True)
class RankOverride:
	"""A rank set by hand for one account and role, used instead of OverFast's."""
	rank: Rank
	baseline: Rank | None  # OverFast's rank when the override was set, None if it had none

	def applies(self, current: Rank | None) -> bool:
		"""Whether to still use the override, given OverFast's current rank (None if not found or unranked).

		It lasts until OverFast shows a rank other than the baseline. OverFast having
		no rank never ends it, so it also covers private and missing accounts.
		"""
		return current is None or current == self.baseline

def _to_data(rank: Rank) -> RankData:
	return RankData(division=rank.division, tier=rank.tier)

def _to_rank(data: RankData) -> Rank:
	return Rank(data['division'], data['tier'])

class Config:
	"""Linked Overwatch accounts per Discord user, and their rank overrides. Stored to disk."""
	_data: ConfigFile

	def __init__(self):
		try:
			with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
				self._data = json.load(f)
		except FileNotFoundError:
			self._data = ConfigFile(users={})

	def save(self) -> None:
		"""Writes to a temp file then swaps it in, so a crash mid-write can't corrupt the config."""
		tmp = CONFIG_FILE.with_suffix('.json.tmp')
		with open(tmp, 'w', encoding='utf-8') as f:
			json.dump(self._data, f, indent=2)
		os.replace(tmp, CONFIG_FILE)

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
		return {
			role: RankOverride(_to_rank(data['rank']), _to_rank(data['baseline']) if data['baseline'] else None)
			for role, data in overrides.items()
		}

	def set_override(self, user_id: int, battletag: str, role: str, override: RankOverride) -> None:
		"""Sets the rank to use for one of the user's linked accounts in a role, replacing any earlier one."""
		user = self._data['users'][str(user_id)]
		user.setdefault('overrides', {}).setdefault(battletag, {})[role] = OverrideData(
			rank=_to_data(override.rank),
			baseline=_to_data(override.baseline) if override.baseline else None,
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
