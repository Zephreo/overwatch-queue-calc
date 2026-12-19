"""Works out which ranks a set of players can queue together with.

Ranks are compared by Rank.value (Bronze 5 = 0 ... Champion 1 = 44), one point per
division. Players can group when the gap between the group's highest and lowest
rank is within the limit for that highest rank (inclusive), which depends on the queue:

	Highest rank        Role queue (5v5)   Open queue (6v6)
	Diamond or below    6 divisions        10 divisions
	Master              4 divisions        7 divisions
	Grandmaster         3 divisions        3 divisions
	Champion            2 divisions        2 divisions

Role queue uses each player's tank/damage/support ranks with at most 1 tank, 2 damage
and 2 support; open queue uses their open queue rank in any role.

6v6 role queue ('role6', the 2-2-2 Competitive mini season from 8 December 2026 to
4 January 2027) allows 2 tanks, 2 damage and 2 support, using the ranks OverFast shows under
season 2666 (overfast.MINI_SEASON_6V6). Blizzard hasn't said what rank limits it has, so it
uses role queue's until an in-game example says otherwise.

RANK_RULES.md records the in-game examples these limits are worked out from.
"""

import heapq
import itertools
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Iterable, Iterator, Literal, Mapping, Sequence
from .overfast import Rank

Queue = Literal['role', 'role6', 'open']

# Per queue: (Rank.value the highest rank starts at, max gap), checked top down. The gaps
# must never grow as the highest rank goes up, since the searches below rely on that.
SPREAD_LIMITS: dict[str, tuple[tuple[int, int], ...]] = {
	'role': ((Rank('champion', 5).value, 2), (Rank('grandmaster', 5).value, 3), (Rank('master', 5).value, 4), (0, 6)),
	'open': ((Rank('champion', 5).value, 2), (Rank('grandmaster', 5).value, 3), (Rank('master', 5).value, 7), (0, 10)),
}
# Unconfirmed: the same as role queue until an in-game example says otherwise (see RANK_RULES.md).
SPREAD_LIMITS['role6'] = SPREAD_LIMITS['role']

# Most players in a group: role queue is 5v5, 6v6 role queue and open queue 6v6.
MAX_GROUP_SIZE: dict[str, int] = {'role': 5, 'role6': 6, 'open': 6}

# Most players per role in a role queue group.
ROLE_QUEUE_LIMITS = {'tank': 1, 'damage': 2, 'support': 2}

# Most players per role in each queue with fixed roles (open queue has none).
ROLE_LIMITS: dict[str, dict[str, int]] = {'role': ROLE_QUEUE_LIMITS, 'role6': {'tank': 2, 'damage': 2, 'support': 2}}


def max_spread(highest: Rank, queue: Queue = 'role') -> int:
	"""The largest rank gap (in divisions, inclusive) allowed in a group whose highest rank is 'highest'."""
	for start, spread in SPREAD_LIMITS[queue]:
		if highest.value >= start:
			return spread
	return SPREAD_LIMITS[queue][-1][1]

def can_group(ranks: Iterable[Rank], queue: Queue = 'role') -> bool:
	"""Whether players with these ranks are close enough to queue together."""
	ranks = list(ranks)
	if not ranks:
		return True
	highest = max(ranks, key=lambda r: r.value)
	lowest = min(ranks, key=lambda r: r.value)
	return highest.value - lowest.value <= max_spread(highest, queue)


@dataclass(frozen=True)
class RankOption:
	"""One way a player could queue: an account, a role, and that account's rank in it."""
	player_id: str  # OverFast id of the account, 'Name-1234'
	role: str  # One of overfast.ROLES
	rank: Rank

@dataclass(frozen=True)
class GroupConfiguration:
	"""One RankOption per player: a way the players could queue together."""
	picks: dict[int, RankOption]  # Keyed by Discord user id
	queue: Queue = 'role'

	@property
	def highest(self) -> Rank:
		return max((o.rank for o in self.picks.values()), key=lambda r: r.value)

	@property
	def lowest(self) -> Rank:
		return min((o.rank for o in self.picks.values()), key=lambda r: r.value)

	@property
	def spread(self) -> int:
		"""The gap between the highest and lowest rank, in divisions."""
		return self.highest.value - self.lowest.value

	@property
	def allowed_spread(self) -> int:
		"""The largest spread this group's queue allows for its highest rank."""
		return max_spread(self.highest, self.queue)

	@property
	def over_limit(self) -> int:
		"""How many divisions the spread is over the allowed spread. 0 or less if they can queue."""
		return self.spread - self.allowed_spread


def rank_options(accounts: Mapping[str, Mapping[str, Rank]]) -> list[RankOption]:
	"""Every ranked account and role across one player's linked accounts.

	Args:
		accounts: Each account's ranks by role, keyed by OverFast player id. Unranked roles are left out.
	"""
	return [RankOption(player_id, role, rank) for player_id, ranks in accounts.items() for role, rank in ranks.items()]

def group_configurations(
	options: Mapping[int, Sequence[RankOption]],
	queue: Queue = 'role',
	role_limits: Mapping[str, int] | None = None,
) -> list[GroupConfiguration]:
	"""Every way the given players can queue together, picking one account and role each.

	Args:
		options: Each player's RankOptions (see rank_options), keyed by Discord user id.
		queue: 'role' (5v5) and 'role6' (6v6) use tank/damage/support ranks and cap each role at
			role_limits. 'open' uses open queue ranks only. Each has its own spread limits and group size.
		role_limits: Most players per role in role queue. Default: the queue's ROLE_LIMITS.

	Returns:
		The valid configurations, tightest rank spread first. Empty if the players can't
		all queue together, e.g. someone has no usable rank or there are too many players.
	"""
	# Adding players only widens the gap, and a higher top rank only tightens the
	# limit, so a group that is already too wide can never become valid.
	results = list(_search(options, queue, role_limits, lambda lowest, highest: highest.value - lowest.value > max_spread(highest, queue)))
	results.sort(key=lambda config: config.spread)
	return results

def most_interesting_first(configurations: Sequence[GroupConfiguration]) -> Iterator[int]:
	"""Yields the configurations' indexes, each next the one that shows the most the ones before it haven't.

	What a configuration shows, most telling first:
	1. the roles each player can play, and the accounts they can play on;
	2. each player's account and role together (e.g. tank on their second account, having seen both already);
	3. two players' picks together, e.g. two changes seen in different configurations, now in the same one,
	   showing they can happen at once.
	Configurations are compared on the first of these, then the next, and so on. Ties keep the order given
	(group_configurations gives tightest spread first), as do all the rest once nothing new is left.
	"""
	# Each configuration's features, per kind above, as ints. Options are shared between configurations,
	# so each player's option is worked out once.
	ids: dict[object, int] = {}
	option_features: dict[tuple[int, int], tuple[int, int, int]] = {}
	features: list[tuple[list[int], list[int], list[int]]] = []
	for config in configurations:
		played, picked = [], []
		for user, option in config.picks.items():
			key = (user, id(option))
			if key not in option_features:
				option_features[key] = (ids.setdefault((user, 'role', option.role), len(ids)),
					ids.setdefault((user, 'account', option.player_id), len(ids)),
					ids.setdefault((user, option.player_id, option.role), len(ids)))
			role, account, pick = option_features[key]
			played += (role, account)
			picked.append(pick)
		picked.sort()  # So a pair is the same int whichever order the players come in
		pairs = [first << 32 | second for first, second in itertools.combinations(picked, 2)]
		features.append((played, picked, pairs))

	# Lazy greedy: what a configuration would show can only shrink as others are picked, so each is only
	# scored again when it reaches the top, and is picked if it still beats the next one's last score.
	# Scores are negated, so the most new comes first, and the heap holds the best each could still be.
	seen_played, seen_picked, seen_pairs = set(), set(), set()
	heap = [((-len(played), -len(picked), -len(pairs)), index) for index, (played, picked, pairs) in enumerate(features)]
	heapq.heapify(heap)
	while heap:
		if not any(heap[0][0]):
			yield from sorted(index for _, index in heap)  # Nothing new left anywhere
			return
		_, index = heapq.heappop(heap)
		played, picked, pairs = features[index]
		score = (len(seen_played.intersection(played)) - len(played), -len(picked), -len(pairs))
		if heap and score[0] > heap[0][0][0]:
			heapq.heappush(heap, (score, index))  # Already behind on the first kind, so the rest can wait
			continue
		score = (score[0], len(seen_picked.intersection(picked)) - len(picked), len(seen_pairs.intersection(pairs)) - len(pairs))
		if heap and (score, index) > heap[0]:
			heapq.heappush(heap, (score, index))
			continue
		yield index
		seen_played.update(played)
		seen_picked.update(picked)
		seen_pairs.update(pairs)

def closest_configurations(
	options: Mapping[int, Sequence[RankOption]],
	queue: Queue = 'role',
	role_limits: Mapping[str, int] | None = None,
	count: int = 3,
) -> list[GroupConfiguration]:
	"""The configurations nearest to being allowed, for when group_configurations finds none.

	Only the rank-spread limit is relaxed; role limits and one account per player still
	apply. Takes the same arguments as group_configurations.

	Returns:
		Up to 'count' configurations, fewest divisions over the limit first (see
		GroupConfiguration.over_limit), then smallest spread. Empty if the players can't
		be grouped for another reason, e.g. someone has no usable rank.
	"""
	def closeness(spread: int, highest: Rank) -> tuple[int, int]:
		return spread - max_spread(highest, queue), spread

	closest: list[GroupConfiguration] = []

	def too_far(lowest: Rank, highest: Rank) -> bool:
		# Both parts of closeness only grow as players are added, so a partial group
		# that's no closer than the current last place can't make the list.
		if len(closest) < count:
			return False
		last = closest[-1]
		return closeness(highest.value - lowest.value, highest) >= closeness(last.spread, last.highest)

	for config in _search(options, queue, role_limits, too_far):
		closest.append(config)
		closest.sort(key=lambda c: closeness(c.spread, c.highest))
		del closest[count:]
	return closest

def _search(
	options: Mapping[int, Sequence[RankOption]],
	queue: Queue,
	role_limits: Mapping[str, int] | None,
	too_wide: Callable[[Rank, Rank], bool],
) -> Iterator[GroupConfiguration]:
	"""Yields every pick of one option per player that fits the queue, without two players sharing an account.

	A partial group is dropped as soon as too_wide(lowest, highest) is true, so it must only
	be true for groups that adding more players can't make acceptable.
	"""
	users = list(options)
	if not users or len(users) > MAX_GROUP_SIZE[queue]:
		return
	if role_limits is None:
		role_limits = ROLE_LIMITS.get(queue, {})

	def usable(option: RankOption) -> bool:
		return option.role == 'open' if queue == 'open' else option.role in role_limits

	# dict.fromkeys drops repeated options while keeping their order.
	candidates = {user: list(dict.fromkeys(o for o in options[user] if usable(o))) for user in users}
	# Players with the fewest options go first so dead ends are found sooner.
	search_order = sorted(users, key=lambda user: len(candidates[user]))

	picks: dict[int, RankOption] = {}
	role_counts: Counter[str] = Counter()
	used_accounts: set[str] = set()

	def search(depth: int, lowest: Rank | None, highest: Rank | None) -> Iterator[GroupConfiguration]:
		if depth == len(search_order):
			yield GroupConfiguration({user: picks[user] for user in users}, queue)
			return
		user = search_order[depth]
		for option in candidates[user]:
			if option.player_id in used_accounts:
				continue  # Two players can't be on the same account
			if queue != 'open' and role_counts[option.role] >= role_limits[option.role]:
				continue
			low = option.rank if lowest is None or option.rank.value < lowest.value else lowest
			high = option.rank if highest is None or option.rank.value > highest.value else highest
			if too_wide(low, high):
				continue
			picks[user] = option
			role_counts[option.role] += 1
			used_accounts.add(option.player_id)
			yield from search(depth + 1, low, high)
			del picks[user]
			role_counts[option.role] -= 1
			used_accounts.discard(option.player_id)

	yield from search(0, None, None)

def viable_options(configurations: Iterable[GroupConfiguration]) -> dict[int, list[RankOption]]:
	"""For each player, the options that appear in at least one valid configuration."""
	viable: dict[int, list[RankOption]] = {}
	for config in configurations:
		for user, option in config.picks.items():
			user_options = viable.setdefault(user, [])
			if option not in user_options:
				user_options.append(option)
	return viable
