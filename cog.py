import asyncio
import itertools
import logging
import re
import time
from typing import Iterable, Literal
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from text_width import CHAT_WIDTH, line_width, padding, text_width  # The host's, in status-updater/text_width/
from util import admins_only, ephemeral  # The host's util.py
from .grouping import (MAX_GROUP_SIZE, GroupConfiguration, Queue, RankOption, closest_configurations, group_configurations,
	most_interesting_first, rank_options)
from .overfast import (DIVISIONS, MINI_SEASON_6V6, ROLES, TIERS_PER_DIVISION, OverfastClient, OverfastError, PlayerNotFound, PlayerSummary,
	Rank, normalize_battletag, to_player_id)
from .blizzard import resolve_player_id
from .store import Config, RankOverride, SummaryCache

MESSAGE_LIMIT = 2000  # Discord's max message length
MENTION = re.compile(r'<@!?(\d+)>')
ROLE_LETTERS = {'tank': 'T', 'damage': 'D', 'support': 'S', 'open': 'O'}
ROLE_NAMES = {'tank': 'Tank', 'damage': 'Damage', 'support': 'Support', 'open': 'Open Queue'}
QUEUE_NAMES = {'role': 'role queue', 'role6': '6v6 role queue', 'open': 'open queue'}
PreferredRole = Literal['tank', 'damage', 'support', 'open']  # 'open' is the same as mode 'open'
QUEUE_DESCRIPTION = "Show which accounts and roles let these players queue together"
QUEUE_PARAMS = {
	'players': "The players to queue with, as mentions, e.g. @Alex @Alphacow. In a voice chat: the call by default",
	'mode': "Role queue (5v5, the default), role6 (6v6 role queue, 2-2-2 mini season) or open queue (6v6)",
	'prefer': "Only show groups where you play this role (adds you if not mentioned). Open = open queue",
}

def join_within_limit(blocks: list[str], separator: str = '\n\n') -> list[str]:
	"""Joins blocks of text into as few messages as fit Discord's length limit, keeping each block whole."""
	messages: list[str] = []
	for block in blocks:
		if messages and len(messages[-1]) + len(separator) + len(block) <= MESSAGE_LIMIT:
			messages[-1] += separator + block
		else:
			messages.append(block)
	return messages

class Filler(str):
	"""A pick that only fills a gap in the grid (see Overwatch._lay_out), e.g. 'Unranked' where an account has no
	rank for a role: shown where a pick after it on its line needs it to keep its column, left out at a line's end."""

def account_name(player_id: str) -> str:
	"""'Name-1234' -> 'Name'."""
	name, sep, _ = player_id.rpartition('-')
	return name if sep else player_id

class Overwatch(commands.Cog):
	"""Overwatch features for the bot."""

	# All commands live under '/ow ...' so they can't clash with the host's commands.
	group = app_commands.Group(name='ow', description="Overwatch commands")
	account = app_commands.Group(name='account', description="Manage linked Overwatch accounts", parent=group)

	def __init__(self, bot: commands.Bot):
		self.bot = bot
		# Child of the host's logger, so output goes to the same terminal and output.log.
		self.log = logging.getLogger('voice-channel-status.overwatch')
		self.config = Config()
		self.summary_cache = SummaryCache()

	async def cog_load(self) -> None:
		"""Called when the extension is loaded. Start background tasks / load config here."""
		self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
		self.overfast = OverfastClient(self.session)
		self.app_emojis = await self._fetch_app_emojis()
		self.log.info(f"Overwatch extension loaded with {len(self.app_emojis)} application emojis")

	async def cog_unload(self) -> None:
		"""Called when the extension is unloaded. Stop background tasks / close sessions here."""
		await self.session.close()
		self.log.info("Overwatch extension unloaded")

	async def _fetch_app_emojis(self) -> dict[str, str]:
		"""The bot's application emojis by name, e.g. {'diamond2': '<:diamond2:123>'}."""
		if self.bot.application_id is None:
			return {}  # Not logged in
		try:
			emojis = await self.bot.fetch_application_emojis()
		except discord.HTTPException as e:
			self.log.warning(f"Couldn't fetch application emojis, ranks will show as text: {e}")
			return {}
		return {emoji.name: str(emoji) for emoji in emojis}

	def rank_emoji(self, rank: Rank) -> str:
		"""The rank's application emoji (see assets/upload_emojis.py), or its name as text if it's missing."""
		name = f'{rank.division}{rank.tier}'
		return self.app_emojis.get(name, f':{name}:')

	def _rank_pick(self, role: str, rank: Rank | None) -> str:
		"""':tank::diamond4: Diamond 4', or 'T: Diamond 4' without the emojis. No rank gives a Filler,
		':tank::unranked: Unranked'."""
		if rank is None:
			return Filler(f"{(self.role_label(role) + self.app_emojis.get('unranked', '')).rstrip()} Unranked")
		icons = self.role_label(role) + self.app_emojis.get(f'{rank.division}{rank.tier}', '')
		return f"{icons.rstrip()} {rank}"

	@staticmethod
	def _in_call_chat(interaction: discord.Interaction) -> bool:
		"""Whether the command was run in a voice (or stage) channel's chat."""
		return getattr(interaction.channel, 'type', None) in (discord.ChannelType.voice, discord.ChannelType.stage_voice)

	@classmethod
	def _chat_width(cls, interaction: discord.Interaction) -> float | None:
		"""How wide a reply's lines can be, in px. A voice channel's chat opens in a narrow panel beside the
		call, so lines there are fitted to it. Other channels are wide enough not to need it (None)."""
		return CHAT_WIDTH if cls._in_call_chat(interaction) else None

	def role_label(self, role: str) -> str:
		"""The role's application emoji (see assets/upload_emojis.py), or 'T: ' etc. if it's missing."""
		return self.app_emojis.get(role, f'{ROLE_LETTERS[role]}: ')

	@group.command(name='rank', description="Show competitive ranks for a BattleTag, or a member's linked accounts")
	@app_commands.describe(
		battletag="BattleTag to look up, e.g. Name#1234 (letter case matters)",
		member="Show this member's linked accounts instead (default: you)",
	)
	async def rank(self, interaction: discord.Interaction, battletag: str | None = None, member: discord.User | None = None) -> None:
		if battletag:
			await self._show_ranks(interaction, [(normalize_battletag(battletag), None)])
		else:
			await self._show_member_ranks(interaction, member or interaction.user)

	async def _show_member_ranks(self, interaction: discord.Interaction, member: discord.User | discord.Member) -> None:
		"""Replies with the ranks of a member's linked accounts, as /ow rank does (also used by /ow queue
		for a single player)."""
		battletags = self.config.get_battletags(member.id)
		if not battletags:
			no_accounts = f"{member.display_name} has no linked Overwatch accounts. Link one with `/ow account add`."
			if interaction.response.is_done():
				await interaction.followup.send(no_accounts, allowed_mentions=discord.AllowedMentions.none())
			else:
				await interaction.response.send_message(no_accounts, ephemeral=ephemeral(interaction))
			return
		await self._show_ranks(interaction, [(tag, member.id) for tag in battletags])

	async def _show_ranks(self, interaction: discord.Interaction, lookups: list[tuple[str, int | None]]) -> None:
		"""Replies with these accounts' ranks, as /ow rank does: (BattleTag, the user it's linked to or None) each."""
		if not interaction.response.is_done():
			await interaction.response.defer(thinking=True)
		accounts = await asyncio.gather(*(self._account_ranks(tag, user_id) for tag, user_id in lookups))
		for message in join_within_limit(self._format_accounts(accounts, self._chat_width(interaction))):
			# The BattleTag is user input, so never let it ping anyone.
			await interaction.followup.send(message, allowed_mentions=discord.AllowedMentions.none())

	async def _account_ranks(self, battletag: str, user_id: int | None = None) -> list[str | dict[str, Rank]]:
		"""An account's lines for /ow rank: text, and its ranks by role for _format_accounts to lay out, e.g.

			['**Nacho#12476** (Season 25)', {'tank': Rank('diamond', 1), 'damage': Rank('master', 4), ...}]

		The PC ranks are role queue's (5v5). While the profile's last season played is the 6v6 mini season, its
		6v6 role queue ranks get a line of their own after a '6v6 role queue (Season 2666)' line, and the role
		queue ranks are the last ones seen before it (see PlayerSummary.remembering). Console ranks, if any, get
		a line of their own after a 'Console (Season 25)' line. Given the user the account is linked to, their
		overrides silently replace OverFast's PC role queue ranks.
		"""
		summary, error = await self._fetch_summary(battletag, user_id)
		ranks, _ = self._effective_ranks(user_id, battletag, summary)
		# Only the 6v6 mini season's own ranks; open queue is already on the role queue line.
		mini = {role: rank for role, rank in summary.pc_ranks('role6').items() if role != 'open'} if summary and summary.in_mini_season else {}
		console = summary.console.roles() if summary and summary.console else {}
		if not ranks and not mini and not console:
			if isinstance(error, PlayerNotFound):
				return [f"**{battletag}**: profile is private"]
			if error:
				return [f"**{battletag}**: couldn't reach the OverFast API, try again later"]
			return [f"**{battletag}**: no competitive ranks, the profile may be private"]

		season = summary.role_queue_season if ranks and summary else None
		lines: list[str | dict[str, Rank]] = [f"**{battletag}**{f' (Season {season})' if season else ''}"]
		if ranks:
			lines.append(ranks)
		if mini:
			lines += [f"6v6 role queue (Season {MINI_SEASON_6V6})", mini]
		if console:
			lines += [f"Console (Season {summary.console.season})", console]
		return lines

	def _format_accounts(self, accounts: list[list[str | dict[str, Rank]]], max_width: float | None = None) -> list[str]:
		"""Each account's lines from _account_ranks as one block of text. The ranks are lined up in columns
		down the whole reply, one per role, as /ow queue lines up its picks (see _lay_out): a role an account
		has no rank for shows as Unranked where a rank after it on its line needs it to stay under its role,
		and is left out at a line's end."""
		rows = [line for lines in accounts for line in lines if isinstance(line, dict)]
		roles = [role for role in ROLES if any(role in row for row in rows)]
		laid_out = iter(self._lay_out([[[self._rank_pick(role, row.get(role)) for role in roles]] for row in rows], max_width))
		return ['\n'.join(text for line in lines for text in (next(laid_out) if isinstance(line, dict) else [line])) for lines in accounts]

	async def _player_id(self, battletag: str, user_id: int | None = None) -> str:
		"""What to look a BattleTag up by on OverFast: its exact Blizzard player ID, so other
		accounts with the same name can't be picked instead.

		A linked BattleTag's ID is stored the first time it's found. If Blizzard can't be asked,
		this falls back to the BattleTag itself and lets OverFast match it.
		"""
		if user_id is not None and (stored := self.config.get_player_id(user_id, battletag)):
			return stored
		player_id = await resolve_player_id(self.session, battletag)
		if player_id is None:
			return to_player_id(battletag)
		if user_id is not None and self.config.find_battletag(user_id, battletag) == battletag:
			self.config.set_player_id(user_id, battletag, player_id)
		return player_id

	async def _fetch_summary(self, battletag: str, user_id: int | None = None) -> tuple[PlayerSummary | None, OverfastError | None]:
		"""An account's OverFast summary, or the error if OverFast couldn't provide it.

		Pass the user a BattleTag is linked to so its stored player ID is used (see _player_id).
		A summary from the last 30 minutes is reused without asking OverFast. When OverFast fails,
		or shows no ranks where it used to (usually a profile gone private), the last summary seen
		is used however old, as if OverFast had returned it.
		"""
		cached = self.summary_cache.get(battletag)
		if cached and cached.fresh:
			return cached.summary, None
		try:
			summary, error = await self.overfast.get_player_summary(await self._player_id(battletag, user_id)), None
		except OverfastError as e:
			if not isinstance(e, PlayerNotFound):
				self.log.warning(f"OverFast lookup failed for {battletag}: {e}")
			summary, error = None, e
		if cached and (summary is None or (cached.summary.has_ranks() and not summary.has_ranks())):
			fetched = time.strftime('%Y-%m-%d %H:%M', time.localtime(cached.fetched_at))
			self.log.info(f"Using {battletag}'s summary from {fetched}: OverFast {'failed' if error else 'showed no ranks'}")
			return cached.summary, None
		if summary:
			# While OverFast only shows the 6v6 mini season, keep the role queue ranks seen before it.
			summary = summary.remembering(cached.summary if cached else None)
			self.summary_cache.put(battletag, summary)
		return summary, error

	def _effective_ranks(self, user_id: int | None, battletag: str, summary: PlayerSummary | None, queue: str = 'role') -> tuple[dict[str, Rank], set[str]]:
		"""An account's PC ranks by role with the user's overrides applied, and which roles were overridden.
		queue 'role' gives the role queue (5v5) tank, damage and support ranks, 'role6' the 6v6 mini season's
		(see PlayerSummary.pc_ranks).

		Overrides that OverFast has moved past (see RankOverride.applies) are cleared here.
		"""
		current = summary.pc_ranks(queue) if summary else {}
		ranks, overridden = dict(current), set()
		overrides = self.config.get_overrides(user_id, battletag) if user_id is not None else {}
		for role, override in overrides.items():
			if queue == 'role6' and role != 'open':
				continue  # Overrides are for role queue (5v5) ranks
			if override.applies(current.get(role)):
				ranks[role] = override.rank
				overridden.add(role)
			else:
				self.config.clear_override(user_id, battletag, role)
				self.log.info(f"Cleared {battletag}'s {role} override of {override.rank}: OverFast went from {override.baseline} to {current[role]}")
		return {role: ranks[role] for role in ROLES if role in ranks}, overridden

	# Slash commands can't have aliases, so 'q' and 'queue' are two commands sharing one implementation.
	@group.command(name='queue', description=QUEUE_DESCRIPTION)
	@app_commands.describe(**QUEUE_PARAMS)
	async def queue(self, interaction: discord.Interaction, players: str | None = None, mode: Queue = 'role', prefer: PreferredRole | None = None) -> None:
		await self._queue(interaction, players, mode, prefer)

	@group.command(name='q', description=QUEUE_DESCRIPTION)
	@app_commands.describe(**QUEUE_PARAMS)
	async def q(self, interaction: discord.Interaction, players: str | None = None, mode: Queue = 'role', prefer: PreferredRole | None = None) -> None:
		await self._queue(interaction, players, mode, prefer)

	@group.command(name='oq', description="Show which accounts let these players open queue together")
	@app_commands.describe(players=QUEUE_PARAMS['players'])
	async def oq(self, interaction: discord.Interaction, players: str | None = None) -> None:
		await self._queue(interaction, players, 'open', None)

	async def _queue(self, interaction: discord.Interaction, players: str | None, mode: Queue, prefer: PreferredRole | None) -> None:
		if prefer == 'open':
			# Open queue has no fixed roles, so preferring open just means open queue.
			mode, prefer = 'open', None
		if players:
			user_ids = list(dict.fromkeys(int(user_id) for user_id in MENTION.findall(players)))
			problem = None if user_ids else "Mention the players to queue with, e.g. `@Alex @Alphacow`."
		else:
			user_ids, problem = self._players_in_call(interaction)
		if problem:
			await interaction.response.send_message(problem, ephemeral=ephemeral(interaction))
			return
		if prefer and mode == 'open':
			await interaction.response.send_message("`prefer` only works in role queue, open queue has no fixed roles.", ephemeral=ephemeral(interaction))
			return
		added_sender = bool(prefer) and interaction.user.id not in user_ids
		if added_sender:
			# Preferring a role means you're playing, so you're in the group without mentioning yourself.
			user_ids.insert(0, interaction.user.id)
		if len(user_ids) > MAX_GROUP_SIZE[mode]:
			if players:
				including = ", including you" if added_sender else ""
				too_many = f"{QUEUE_NAMES[mode].capitalize()} groups can have at most {MAX_GROUP_SIZE[mode]} players{including}."
			else:
				too_many = (f"{len(user_ids)} people{' including you' if added_sender else ''} in this call have linked accounts, but {QUEUE_NAMES[mode]} "
					f"groups can have at most {MAX_GROUP_SIZE[mode]} players. Mention the players to queue with, e.g. `@Alex @Alphacow`.")
			await interaction.response.send_message(too_many, ephemeral=ephemeral(interaction))
			return

		await interaction.response.defer(thinking=True)
		# In a server the bot is in, players are looked up as members, for their server nicknames.
		# Anywhere else (DMs, or a server only the user installed the bot in) they're looked up as users.
		guild = self.bot.get_guild(interaction.guild_id) if interaction.guild_id else None
		members: dict[int, discord.User | discord.Member] = {}
		for user_id in user_ids:
			try:
				if guild:
					members[user_id] = guild.get_member(user_id) or await guild.fetch_member(user_id)
				else:
					members[user_id] = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
			except discord.NotFound:
				missing = "isn't in this server" if guild else "isn't a Discord user"
				await interaction.followup.send(f"<@{user_id}> {missing}.", allowed_mentions=discord.AllowedMentions.none())
				return
		if len(members) == 1:
			# Nobody to queue with, so their ranks instead, as /ow rank shows them.
			await self._show_member_ranks(interaction, next(iter(members.values())))
			return

		fetched = await asyncio.gather(*(self._member_rank_options(member, mode) for member in members.values()))
		options = {user_id: member_options for user_id, (member_options, _) in zip(members, fetched)}
		problems = [problem for _, member_problems in fetched for problem in member_problems]
		if prefer:
			# Only the sender's picks in that role, so the closest matchups keep them in it too.
			sender_options = options[interaction.user.id]
			options[interaction.user.id] = [option for option in sender_options if option.role == prefer]
			if sender_options and not options[interaction.user.id]:
				problems.append(f"You have no PC {ROLE_NAMES[prefer]} rank on any linked account")
		configurations = group_configurations(options, mode)
		closest = [] if configurations else closest_configurations(options, mode)
		message = self._format_queue(configurations, closest, members, problems, interaction.user.id, prefer, self._chat_width(interaction))
		await interaction.followup.send(message, allowed_mentions=discord.AllowedMentions.none())

	def _players_in_call(self, interaction: discord.Interaction) -> tuple[list[int], str | None]:
		"""For /ow queue with no players given: in a voice channel's chat, everyone in the call who has a linked
		account, you first. Otherwise, or if there's nobody, why not, as the reply to send instead."""
		mention = "Mention the players to queue with, e.g. `@Alex @Alphacow`"
		if not self._in_call_chat(interaction):
			return [], f"{mention}, or run it in a voice channel's chat to queue with the people in the call."
		call = self.bot.get_channel(interaction.channel_id)
		if not isinstance(call, (discord.VoiceChannel, discord.StageChannel)):
			return [], f"I can't see who's in this call, since the bot isn't in this server. {mention}."
		in_call = sorted((member for member in call.members if not member.bot), key=lambda member: member.id != interaction.user.id)
		if not in_call:
			return [], f"Nobody's in this call. {mention}."
		linked = [member.id for member in in_call if self.config.get_battletags(member.id)]
		if not linked:
			return [], f"Nobody in this call has a linked Overwatch account (`/ow account add`). {mention}."
		return linked, None

	async def _member_rank_options(self, member: discord.User | discord.Member, mode: Queue) -> tuple[list[RankOption], list[str]]:
		"""Every account/role a member could play in this queue, plus anything that went wrong fetching them."""
		name = discord.utils.escape_markdown(member.display_name)
		battletags = self.config.get_battletags(member.id)
		if not battletags:
			return [], [f"{name} has no linked Overwatch accounts (`/ow account add`)"]

		results = await asyncio.gather(*(self._fetch_summary(tag, member.id) for tag in battletags))
		accounts: dict[str, dict[str, Rank]] = {}
		problems = []
		for tag, (summary, error) in zip(battletags, results):
			ranks, overridden = self._effective_ranks(member.id, tag, summary, 'role6' if mode == 'role6' else 'role')
			# An account with overrides still counts when OverFast can't find it, so that's not a problem.
			if error and not overridden:
				problems.append(f"{name}'s account `{tag}` has a private profile" if isinstance(error, PlayerNotFound) else f"Couldn't fetch {name}'s account `{tag}`")
			if ranks:
				accounts[to_player_id(tag)] = ranks

		# Open queue only uses the open queue rank; role queue uses the rest.
		member_options = [option for option in rank_options(accounts) if (option.role == 'open') == (mode == 'open')]
		if not member_options and (accounts or any(summary for summary, _ in results)):
			problems.append(f"{name} has no PC {QUEUE_NAMES[mode]} ranks, or their profile is private")
		return member_options, problems

	def _format_queue(
		self,
		configurations: list[GroupConfiguration],
		closest: list[GroupConfiguration],
		members: dict[int, discord.User | discord.Member],
		problems: list[str],
		sender_id: int,
		prefer: PreferredRole | None = None,
		max_width: float | None = None,
	) -> str:
		"""The /ow queue reply. Results are lined up in columns and broken into lines no wider than max_width px (see _lay_out)."""
		footer = '\n'.join(f'-# {problem}' for problem in problems)
		if not configurations:
			as_role = f" while you play {ROLE_NAMES[prefer]}" if prefer else ""
			header = f"There's no combination of accounts and roles that lets you queue together{as_role}."
			if not closest:
				return '\n'.join(filter(None, [header, footer]))
			results = self._lay_out(
				self._arrange([self._configuration_picks(config, members) for config in closest]), max_width,
				[f"{config.spread} divisions apart (max {config.allowed_spread})" for config in closest])
			return self._join_results(header + " Closest matchups:\n", results, footer)

		# The roles the person who ran the command can play across all the configurations.
		if sender_id in members:
			sender_roles = {config.picks[sender_id].role for config in configurations}
			header = f"You can play {'/'.join(ROLE_NAMES[role] for role in ROLES if role in sender_roles)} in the following:\n"
		else:
			header = "These players can queue together in the following:\n"
		# Configurations that read the same (e.g. accounts with the same name) are shown once.
		by_text: dict[tuple[tuple[str, ...], ...], tuple[GroupConfiguration, list[list[tuple[int, str]]]]] = {}
		for config in configurations:
			roles = self._configuration_picks(config, members)
			by_text.setdefault(tuple(tuple(text for _, text in role) for role in roles), (config, roles))
		unique = list(by_text.values())
		# The most interesting first: each shows the most the ones above it don't (roles, accounts, then
		# combinations). There can be thousands, but only a few fit in a message, so only those are worked out.
		ordered = (unique[index][1] for index in most_interesting_first([config for config, _ in unique]))
		fitting = self._fitting(ordered)
		return self._join_results(header, self._lay_out(self._arrange(fitting), max_width), footer, len(unique))

	@staticmethod
	def _fitting(results: Iterable[list[list[tuple[int, str]]]]) -> list[list[list[tuple[int, str]]]]:
		"""The results, in order, that could possibly fit in one message: each pick takes at least its text
		and a space or newline, and laying them out only adds padding. At least one."""
		fitting, length = [], 0
		for roles in results:
			length += sum(len(text) + 1 for role in roles for _, text in role)
			if fitting and length > MESSAGE_LIMIT:
				break
			fitting.append(roles)
		return fitting

	def _join_results(self, header: str, results: list[list[str]], footer: str, total: int | None = None) -> str:
		"""The header, each result's lines, then the footer. Results get a blank line between
		them when any takes more than one line, so it's clear where each starts.

		total is how many results there are, when only some of them were laid out (default: all of them)."""
		total = len(results) if total is None else total
		separator = '\n\n' if any(len(lines) > 1 for lines in results) else '\n'
		blocks = ['\n'.join(lines) for lines in results]
		# Keep within Discord's message limit. Results come most interesting (or closest) first,
		# so the ones cut off matter least.
		budget = MESSAGE_LIMIT - len(header) - len(footer) - 40
		shown = []
		for block in blocks:
			if len(block) + len(separator) > budget:
				break
			shown.append(block)
			budget -= len(block) + len(separator)
		if len(shown) < total:
			shown.append(f"…and {total - len(shown)} more")
		return '\n'.join(filter(None, [header, separator.join(shown), footer]))

	def _lay_out(self, results: list[list[list[str]]], max_width: float | None = None, notes: list[str] | None = None) -> list[list[str]]:
		"""Each result's picks as lines of text, laid out in a grid of columns padded with spaces (see
		text_width.padding): the nth pick on every line, in every result, starts the same distance from the
		left, so the columns line up down the whole reply, wrapped lines included.

		results holds each result's picks grouped by role (see _arrange), the same number in every result. A
		pick can be a Filler, which keeps the picks after it on its line in their columns and is left out at a
		line's end. Lines break every few
		picks, as few lines as keep each within max_width px so Discord never wraps one itself, spread as
		evenly as that allows (with no max_width each result is one line). If that takes at least as many lines as there are roles, each role
		gets a line of its own instead, as long as every role fits on one and every result has the same number
		of picks in each role (e.g. full 5-stacks: 1 tank, 2 damage, 2 support). A result's note goes after its
		last pick, lined up with the other notes, or on a line of its own if it doesn't fit there.
		"""
		if not results:
			return []
		space = text_width(' ')
		rows = [[pick for role in roles for pick in role] for roles in results]
		picks = len(rows[0])  # The same in every result: one per player

		def starts(layout: list[list[list[str]]]) -> list[float]:
			"""Where each column starts, in px from the left. A column is as wide as the widest pick in it that
			has another after it on its line: a line's last pick pushes nothing along, so it doesn't count."""
			lines = [line for result in layout for line in result]
			column_starts = [0.0]
			for column in range(max(map(len, lines)) - 1):
				width = max((line_width(line[column]) for line in lines if column < len(line) - 1), default=0)
				column_starts.append(column_starts[-1] + width + space)
			return column_starts

		def line_end(column_starts: list[float], line: list[str]) -> float:
			"""Where a line ends, in px from the left."""
			return column_starts[len(line) - 1] + line_width(line[-1])

		def fits(layout: list[list[list[str]]]) -> bool:
			"""Whether the layout's lines stay within max_width, with some slack for padding's 0.9px."""
			column_starts = starts(layout)
			return max_width is None or max(line_end(column_starts, line) for lines in layout for line in lines) + space / 2 <= max_width

		def trimmed(lines: list[list[str]]) -> list[list[str]]:
			"""The lines without fillers at their ends, which would only push the line's end along, and any
			line left empty."""
			lines = [line[:max((i + 1 for i, pick in enumerate(line) if not isinstance(pick, Filler)), default=0)] for line in lines]
			return [line for line in lines if line]

		def every(per_line: int) -> list[list[list[str]]]:
			return [trimmed([row[first:first + per_line] for first in range(0, picks, per_line)]) for row in rows]

		per_line = picks
		while per_line > 1 and not fits(every(per_line)):
			per_line -= 1
		# As even as the same number of lines allows, e.g. 2 + 2 rather than 3 + 1.
		even = -(-picks // -(-picks // per_line))
		layout = every(even) if fits(every(even)) else every(per_line)
		# Only the picks' lines count here; notes go after them either way. Every result needs the same number
		# of picks in each role, or their lines would be different shapes and players would jump between them.
		by_role = [trimmed(list(roles)) for roles in results]
		same_shape = len({tuple(map(len, roles)) for roles in by_role}) == 1
		if len(layout[0]) > 1 and same_shape and len(by_role[0]) <= len(layout[0]) and fits(by_role):
			layout = by_role
		column_starts = starts(layout)

		# Notes all start just after the longest last line, if they fit there.
		notes_start = max(line_end(column_starts, lines[-1]) for lines in layout) + space
		notes_fit = notes and (max_width is None or notes_start + max(line_width(f"- {note}") for note in notes) + space / 2 <= max_width)

		laid_out = []
		for i, lines in enumerate(layout):
			texts = []
			for line_picks in lines:
				text = ''
				for column, pick in enumerate(line_picks):
					if column:
						text += padding(column_starts[column] - line_width(text))
					text += pick
				texts.append(text)
			if notes and notes_fit:
				texts[-1] += padding(notes_start - line_width(texts[-1])) + f"- {notes[i]}"
			elif notes:
				texts.append(notes[i])  # No leading '- ', which would make it a list item
			laid_out.append(texts)
		return laid_out

	def _arrange(self, results: list[list[list[tuple[int, str]]]]) -> list[list[list[str]]]:
		"""Orders the picks within each role so every player tends to be in the same place in every result,
		e.g. all of one player's accounts down one column. Roles stay in their order. Returns the picks' text.

		Each player gets a home position (counting picks across the roles in order): the one-each assignment
		that the most results can honour, since a result can put a player anywhere among their role's
		positions. Each result then puts every player it can at home, and the rest in the order of their
		homes. Pass only the results that can be shown (see _fitting), so ones cut off can't shape them.
		"""
		if not results:
			return []
		# How many of the results could have each player at each position.
		players = [user_id for role in results[0] for user_id, _ in role]  # Every result has the same players
		reach = {user_id: [0] * len(players) for user_id in players}
		for roles in results:
			first = 0
			for role in roles:
				for user_id, _ in role:
					for position in range(first, first + len(role)):
						reach[user_id][position] += 1
				first += len(role)
		# The first result's own order comes first, so it wins ties.
		positions = max(itertools.permutations(range(len(players))), key=lambda positions: sum(
			reach[user_id][position] for user_id, position in zip(players, positions)))
		homes = dict(zip(players, positions))

		arranged = []
		for roles in results:
			first, ordered = 0, []
			for role in roles:
				slots = range(first, first + len(role))
				at_home = {homes[user_id]: text for user_id, text in role if homes[user_id] in slots}
				others = iter(text for user_id, text in sorted(role, key=lambda pick: homes[pick[0]]) if homes[user_id] not in slots)
				ordered.append([at_home[slot] if slot in at_home else next(others) for slot in slots])
				first += len(role)
			arranged.append(ordered)
		return arranged

	def _configuration_picks(self, config: GroupConfiguration, members: dict[int, discord.User | discord.Member]) -> list[list[tuple[int, str]]]:
		"""The picks grouped by role, tank then damage then support, as (user id, text) in mention order, e.g.
		[[(1, ':tank::gold3: unusual')], [(2, ':damage::diamond2: Nacho'), (3, ':damage::gold1: Alex')], ...].

		Where Discord wraps a line itself (a panel narrower than CHAT_WIDTH, a phone) it can split a pick
		after its emojis. Nothing in the text can stop that: Discord's desktop app (Chromium) allows a line
		break next to an emoji image even beside a word joiner or non-breaking space (tested 2026-11-05).
		"""
		order = list(members)
		picks = sorted(config.picks.items(), key=lambda pick: (ROLES.index(pick[1].role), order.index(pick[0])))
		return [
			[(user_id, f"{self.role_label(option.role)}{self.rank_emoji(option.rank)} {account_name(option.player_id)}") for user_id, option in role_picks]
			for _, role_picks in itertools.groupby(picks, key=lambda pick: pick[1].role)
		]

	@account.command(name='add', description="Link an Overwatch account to your (or another member's) Discord account")
	@admins_only()
	@app_commands.describe(
		battletag="The BattleTag, e.g. Name#1234 (letter case matters)",
		member="Link it to this member instead of you",
	)
	async def account_add(self, interaction: discord.Interaction, battletag: str, member: discord.User | None = None) -> None:
		target = member or interaction.user
		to_target = '' if target.id == interaction.user.id else f" to {target.mention}"
		battletag = normalize_battletag(battletag)
		await interaction.response.defer(ephemeral=ephemeral(interaction), thinking=True)
		# OverFast can't see private profiles, so an account it can't find is still linked.
		summary, error = await self._fetch_summary(battletag)
		if error and not isinstance(error, PlayerNotFound):
			await interaction.followup.send("Couldn't reach the OverFast API, try again later.", ephemeral=ephemeral(interaction))
			return
		if not self.config.add_battletag(target.id, battletag):
			await interaction.followup.send(f"`{battletag}` is already linked{to_target}.", ephemeral=ephemeral(interaction))
			return

		# Remember the exact account, so later lookups can't pick another with the same name.
		if summary is None:
			await self._player_id(battletag, target.id)  # Looks the ID up again and stores it now it's linked
		elif summary.player_id != to_player_id(battletag):
			self.config.set_player_id(target.id, battletag, summary.player_id)
		self.log.info(f"User '{interaction.user.name}' linked Overwatch account '{battletag}' to '{target.name}'")
		private = " Its profile is private, so its ranks can't be seen. Set them with `/ow account override`." if summary is None else ""
		await interaction.followup.send(f"Linked `{battletag}`{to_target}.{private}", ephemeral=ephemeral(interaction))

	@account.command(name='remove', description="Unlink an Overwatch account from your (or another member's) Discord account")
	@admins_only()
	@app_commands.describe(
		battletag="The BattleTag to unlink",
		member="Unlink it from this member instead of you",
	)
	async def account_remove(self, interaction: discord.Interaction, battletag: str, member: discord.User | None = None) -> None:
		target = member or interaction.user
		removed = self.config.remove_battletag(target.id, normalize_battletag(battletag))
		if removed:
			self.log.info(f"User '{interaction.user.name}' unlinked Overwatch account '{removed}' from '{target.name}'")
			from_target = '' if target.id == interaction.user.id else f" from {target.mention}"
			await interaction.response.send_message(f"Unlinked `{removed}`{from_target}.", ephemeral=ephemeral(interaction))
		else:
			owner = 'your account' if target.id == interaction.user.id else target.mention
			await interaction.response.send_message(f"`{battletag}` isn't linked to {owner}.", ephemeral=ephemeral(interaction))

	@account.command(name='override', description="Set a rank to use until OverFast shows a different one")
	@admins_only()
	@app_commands.describe(
		battletag="The linked BattleTag to set the rank for",
		role="Which role's rank to set",
		rank="The rank to use, e.g. Emerald 1. Leave empty to remove the override",
		member="Set it for one of this member's accounts instead of yours",
	)
	async def account_override(
		self,
		interaction: discord.Interaction,
		battletag: str,
		role: Literal['tank', 'damage', 'support', 'open'],
		rank: str | None = None,
		member: discord.User | None = None,
	) -> None:
		target = member or interaction.user
		stored = self.config.find_battletag(target.id, normalize_battletag(battletag))
		if stored is None:
			owner = 'your account' if target.id == interaction.user.id else target.mention
			await interaction.response.send_message(f"`{battletag}` isn't linked to {owner}. Link it first with `/ow account add`.", ephemeral=ephemeral(interaction))
			return

		if rank is None:
			if self.config.clear_override(target.id, stored, role):
				self.log.info(f"User '{interaction.user.name}' removed the {role} override for '{stored}'")
				await interaction.response.send_message(f"Removed the {role} override for `{stored}`.", ephemeral=ephemeral(interaction))
			else:
				await interaction.response.send_message(f"`{stored}` has no {role} override.", ephemeral=ephemeral(interaction))
			return

		new_rank = Rank.from_name(rank)
		if new_rank is None:
			await interaction.response.send_message(f"`{rank}` isn't a rank, use e.g. `Emerald 1`.", ephemeral=ephemeral(interaction))
			return

		await interaction.response.defer(ephemeral=ephemeral(interaction), thinking=True)
		# Remember what OverFast shows now so the override can end when that changes. If OverFast
		# can't be reached there's nothing to compare against, but a missing account is fine.
		summary, error = await self._fetch_summary(stored, target.id)
		if error and not isinstance(error, PlayerNotFound):
			await interaction.followup.send("Couldn't reach the OverFast API, try again later.", ephemeral=ephemeral(interaction))
			return
		baseline = summary.pc_ranks().get(role) if summary else None
		self.config.set_override(target.id, stored, role, RankOverride(new_rank, baseline))
		self.log.info(f"User '{interaction.user.name}' set '{stored}' {role} to {new_rank} (OverFast: {baseline})")
		until = f"OverFast's rank changes from {baseline}" if baseline else "OverFast shows a rank for it"
		await interaction.followup.send(f"`{stored}` will count as {self.rank_emoji(new_rank)} {new_rank} for {role} until {until}.", ephemeral=ephemeral(interaction))

	@account_override.autocomplete('rank')
	async def _rank_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
		typed = current.casefold().replace(' ', '')
		names = [str(Rank.from_value(value)) for value in range(len(DIVISIONS) * TIERS_PER_DIVISION)]
		return [app_commands.Choice(name=name, value=name) for name in names if typed in name.casefold().replace(' ', '')][:25]

	@account_override.autocomplete('battletag')
	@account_remove.autocomplete('battletag')
	async def _linked_battletag_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
		# Suggest the chosen member's BattleTags if one has been picked already, otherwise your own.
		member = getattr(interaction.namespace, 'member', None)
		tags = self.config.get_battletags(member.id if member else interaction.user.id)
		return [app_commands.Choice(name=tag, value=tag) for tag in tags if current.casefold() in tag.casefold()][:25]

	@account.command(name='list', description="List the Overwatch accounts linked to a member, with their ranks")
	@app_commands.describe(member="Whose accounts to list (default: you)")
	async def account_list(self, interaction: discord.Interaction, member: discord.User | None = None) -> None:
		target = member or interaction.user
		tags = self.config.get_battletags(target.id)
		if not tags:
			await interaction.response.send_message(f"{target.display_name} has no linked Overwatch accounts.", ephemeral=ephemeral(interaction))
			return
		await interaction.response.defer(ephemeral=ephemeral(interaction), thinking=True)
		accounts = await asyncio.gather(*(self._account_ranks(tag, target.id) for tag in tags))
		blocks = self._format_accounts(accounts, self._chat_width(interaction))
		blocks[0] = f"{target.display_name}'s Overwatch accounts:\n{blocks[0]}"
		for message in join_within_limit(blocks):
			await interaction.followup.send(message, ephemeral=ephemeral(interaction))

async def setup(bot: commands.Bot) -> None:
	"""A hook for the bot to register the Overwatch cog.

	Args:
		bot: The bot to add this cog to.
	"""
	await bot.add_cog(Overwatch(bot))
