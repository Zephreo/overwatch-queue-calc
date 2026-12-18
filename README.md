# overwatch

Overwatch extension for the [status-updater](https://github.com/Zephreo/status-updater) Discord bot.
It runs inside the status-updater process, on the same bot account.

## Install

Clone into the host's `extensions/` folder. The folder name must be a valid
Python identifier:

```bash
git clone <this-repo-url> path/to/status-updater/extensions/overwatch
```

The host's `cog/bot.py` loads every package in `extensions/` on startup, so
nothing else needs configuring.

## Dependencies

`discord.py` comes from the host's venv. Put any extra packages in a
`requirements.txt` here; the host's `startup.bat` installs it before launch.

## Commands

They work in servers, DMs and group DMs, including where only the user installed the bot (the host allows
user installs). Outside servers the bot is in, `/ow q` looks mentioned players up as Discord users, so it shows
their global display names. `/ow account add|remove|override` change things, so only the host's admins
(`ADMIN_USER_IDS`) can run them.

- `/ow rank [battletag] [member]` - Competitive ranks for a BattleTag, or for a member's linked accounts (default: you).
  An account last played in the 6v6 mini season also gets a `6v6 role queue (Season 2666)` line with those ranks.
  Ranks are lined up in a column per role across all the accounts, the same way as `/ow q`'s picks: a role an
  account has no rank for shows as Unranked (with the `unranked` emoji) where a rank after it on the line needs
  it to stay in its column, and is left out at a line's end. In a voice channel's chat lines too wide for it are broken, e.g. tank and
  damage on one line, support and open queue under them
- `/ow q|queue [players] [mode] [prefer]` - Which linked accounts and roles let the mentioned players (e.g. `@Alex @Alphacow`) queue together.
  Left empty in a voice (or stage) channel's chat, `players` is everyone in that call with a linked account (not
  bots), you first; anywhere else it has to be given. The bot has to be in the server to see who's in the call.
  With only one player (one mention, or one person with a linked account in the call), there's nobody to queue
  with, so it shows their ranks as `/ow rank` does instead.
  `mode` is `role` (5v5, the default), `role6` (6v6 role queue: 2 tank, 2 damage, 2 support, the Competitive
  mini season from 8 December 2026 to 4 January 2027, using the ranks OverFast shows under season 2666, so only
  accounts last played in it) or `open` (6v6, using open queue ranks). OverFast only shows the last season
  played, so while that's the mini season, role queue uses the last ranks the bot cached before it. `prefer` (`tank`, `damage` or
  `support`, role queue and 6v6 role queue only) shows only the groups where you play that role, and adds you to the group if you
  didn't mention yourself. `prefer: open` is the same as `mode: open`. If none can, shows the 3 closest matchups and how many divisions
  apart they are. Results come most interesting first (`grouping.most_interesting_first`): each next one
  is the one that shows the most the ones above it haven't, first the roles each player can play and the
  accounts they can play on, then each account with each role, then pairs of players' picks seen together
  for the first time (two changes shown apart, then both at once). Ties go to the tightest rank spread, and
  only as many as fit in the message are shown. Within each role (roles stay in order: tank, damage, support), picks are ordered so each
  player keeps the same place in every result where they can, e.g. all of one player's accounts down one
  column. Picks are lined up in columns across results, padded with spaces from the host's
  `text_width.padding`. In a voice (or stage) channel's chat, which opens in a narrow panel, results too wide for
  it are broken every few picks, the same in every result, with wrapped lines using the same columns as
  the first, and a blank line between results whenever any takes more than one line. When that takes
  as many lines as there are roles anyway, each role gets a line (tank, damage, support) if every role
  fits on one and every result has the same number of picks in each role (e.g. full 5-stacks), with a
  closest matchup's note after them. Elsewhere each result is one line
- `/ow oq [players]` - `/ow q` in open queue, with no `mode` or `prefer`
- `/ow account add|remove|list [member]` - Link Overwatch accounts to your Discord account, or another member's;
  `list` shows each account's PC ranks, lined up as in `/ow rank`. Accounts OverFast can't see are still linked and shown as having a
  private profile; set their ranks with `/ow account override`
- `/ow account override battletag role [rank] [member]` - Use a rank instead of OverFast's for one account and role,
  until OverFast shows a different rank from when it was set. It still applies while the account isn't found or
  has no rank for that role, and is applied silently everywhere ranks are shown. When OverFast can't see an
  account it saw before, its cached ranks count as OverFast's (see `cache.json` below). Leave `rank` empty to remove it.

## Data

- Ranks come from the [OverFast API](https://overfast-api.tekrop.fr).
  `overfast.py` maps a rank from 0 (Bronze 5) to 44 (Champion 1) for calculations.
- `grouping.py` works out which account/role picks let a set of players queue together,
  using the rank-spread limits for the group's highest rank. Role queue: 6 divisions below
  Master, 4 for Master, 3 for Grandmaster, 2 for Champion. Open queue:
  10 below Master, 7 for Master, 3 for Grandmaster, 2 for Champion. 6v6 role queue: the same as role
  queue for now (unconfirmed). Used by `/ow queue`.
  `RANK_RULES.md` records the in-game examples the limits are worked out from.
- Rank emojis: `assets/build_rank_emojis.py` builds one per rank (e.g. `diamond2`, used by every
  command) and one per division without a number (e.g. `diamond`, no longer used) from Blizzard's icons in
  `assets/ranks/`, plus `unranked`, the Competitive crest in grey (used by `/ow rank` and `/ow account list`), and `assets/upload_emojis.py` uploads them as the bot's application emojis (`--replace`
  after a rebuild). The cog looks them up by name when it loads, falling back to `:diamond2:` text in
  `/ow queue` (and leaving the icon out elsewhere) if one is missing.
- Role emojis: `assets/build_role_emojis.py` builds `tank`, `damage`, `support` and `open`
  from Blizzard's role icons in `assets/roles/`; `/ow queue` shows them in place of `T:`/`D:`/`S:`
  once uploaded with the same script.
- Linked accounts are stored in this folder's `config.json` (gitignored), keyed by
  Discord user id so they apply in every server.
- OverFast summaries are cached per BattleTag in this folder's `cache.json` (gitignored, safe to delete).
  A summary from the last 30 minutes is used without asking OverFast again. When OverFast fails (a private
  profile, rate limits, an outage) or shows no ranks for an account it used to show ranks for, the last
  summary seen is used however old, with nothing in the reply saying so (only the log).
- Exact accounts: many accounts can share a name, and Blizzard's search hides the `#1234`
  part. So when a BattleTag is linked, `blizzard.py` asks Blizzard's career page for it and
  reads the redirect to that account's player ID (without loading the page). The ID is stored
  with the BattleTag and used for OverFast lookups, so another account with the same name can't
  be picked. BattleTags linked earlier get theirs on their first lookup. If Blizzard can't be
  reached, OverFast's own BattleTag lookup is used instead.
