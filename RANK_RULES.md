# Rank range rules

What `grouping.py` uses to decide whether a group can queue together, and the
in-game examples the rules are worked out from. When a group can or can't queue
in a way the bot didn't expect, add it as an example below and adjust
`SPREAD_LIMITS` in `grouping.py` to match.

Ranks are counted in divisions (`Rank.value`): Bronze 5 = 0, Bronze 4 = 1, ...
Gold 1 = 14, Platinum 5 = 15, ... Champion 1 = 44. A group's **gap** is its highest
rank minus its lowest, and the most it's allowed (inclusive) depends on its
**highest** rank.

| Division    | 5  | 4  | 3  | 2  | 1  |
|-------------|----|----|----|----|----|
| Bronze      | 0  | 1  | 2  | 3  | 4  |
| Silver      | 5  | 6  | 7  | 8  | 9  |
| Gold        | 10 | 11 | 12 | 13 | 14 |
| Platinum    | 15 | 16 | 17 | 18 | 19 |
| Emerald     | 20 | 21 | 22 | 23 | 24 |
| Diamond     | 25 | 26 | 27 | 28 | 29 |
| Master      | 30 | 31 | 32 | 33 | 34 |
| Grandmaster | 35 | 36 | 37 | 38 | 39 |
| Champion    | 40 | 41 | 42 | 43 | 44 |

## Current rules

| Highest rank      | Role queue (5v5) | 6v6 role queue | Open queue (6v6) |
|-------------------|------------------|----------------|------------------|
| Diamond or below  | 6                | 6 (guess)      | 10               |
| Master            | 4                | 4 (guess)      | 7                |
| Grandmaster       | 3                | 3 (guess)      | 3                |
| Champion          | 2                | 2 (guess)      | 2                |

Role queue groups have at most 5 players (1 tank, 2 damage, 2 support) and use
each player's rank in the role they play. Open queue groups have at most 6 and use
open queue ranks.

6v6 role queue (`role6`, the 2-2-2 Competitive mini season from 8 December 2026 to
4 January 2027) groups have at most 6 players (2 tank, 2 damage, 2 support) and use the
ranks OverFast shows under season 2666, which a profile shows when that's the last season
it played. Blizzard hasn't published its grouping rules, so the bot uses the role queue
limits. Add an example below
when the game allows or refuses a 6v6 role queue group, and set `SPREAD_LIMITS['role6']`
in `grouping.py` to match.

Where the numbers come from:

- **Original table:** role queue 6 below Master, 4 Master, 3 Grandmaster,
  2 Champion; open queue 10 below Master, 7 Master, 3 Grandmaster, 2 Champion.
- **Platinum or below is 6 (role queue):** for a while it was 7, set by hand and never
  confirmed: first "Emerald or below is 7", narrowed to Platinum after example 1.
  Example 3 shows Platinum allows less than 7, so it's back to the original 6.
- **Emerald is 6 (role queue):** example 1 shows it's less than 7.
- **Diamond is 6 (role queue):** example 2 shows it's at least 6.

Unknowns worth testing: whether Gold or below allows 7, whether Diamond allows 7,
and whether any of the Master and above limits are wrong.

Ranks here are the ones the game shows (e.g. at the start of the match), which can be
ahead of OverFast: a player's profile can take a while to show a new rank. Until it
does, `/ow account override` makes the bot use the right one.

## Examples

### 1. Role queue: couldn't queue (2026-11-01)

| Role    | Account      | Rank       | Value |
|---------|--------------|------------|-------|
| Tank    | Zephreo      | Platinum 1 | 19    |
| Damage  | Abran        | Platinum 1 | 19    |
| Damage  | FIZZGIZZ     | Platinum 4 | 16    |
| Support | IsoBlackJack | Emerald 5  | 20    |
| Support | ItsHighNoon  | Emerald 2  | 23    |

Highest Emerald 2 (23), lowest Platinum 4 (16): **gap 7**. The game refused it,
so a group topped by Emerald allows less than 7. The rule was "Emerald or below
is 7", which said this group could queue; it became "Platinum or below is 7".

### 2. Role queue: could queue (2026-11-09)

| Role    | Account       | Rank       | Value |
|---------|---------------|------------|-------|
| Tank    | Zephreo       | Emerald 4  | 21    |
| Damage  | vDeixo        | Platinum 1 | 19    |
| Damage  | alphacow#3711 | Diamond 5  | 25    |
| Support | IsoBlackJack  | Emerald 4  | 21    |
| Support | Abran         | Emerald 1  | 24    |

Highest Diamond 5 (25), lowest Platinum 1 (19): **gap 6**. The game let it queue,
so a group topped by Diamond allows at least 6, as the rules already said. The bot
still said they couldn't, because OverFast had vDeixo's damage at Platinum 2 (18),
one division behind the game, which made the gap 7.

### 3. Role queue: couldn't queue (2026-11-27)

| Role    | Account      | Rank       | Value |
|---------|--------------|------------|-------|
| Tank    | vDeixo       | Platinum 2 | 18    |
| Damage  | Abran        | Platinum 3 | 17    |
| Damage  | IsoBlackJack | Gold 4     | 11    |
| Support | NightRaven   | Gold 4     | 11    |

Highest Platinum 2 (18), lowest Gold 4 (11): **gap 7**. The game refused it, so a
group topped by Platinum allows less than 7. The rule was "Platinum or below is 7",
which said this group could queue; role queue below Master became 6 throughout.
These ranks are the ones `/ow q` showed (OverFast's), not checked against the game.
