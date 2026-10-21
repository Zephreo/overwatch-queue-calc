import logging
from pathlib import Path
import discord
from discord import app_commands
from discord.ext import commands

# Kept inside the extension folder so it never collides with the host's config.json.
CONFIG_FILE = Path(__file__).resolve().parent / 'config.json'

class Overwatch(commands.Cog):
	"""Overwatch features for the bot."""

	# All commands live under '/overwatch ...' so they can't clash with the host's commands.
	group = app_commands.Group(name='overwatch', description="Overwatch commands")

	def __init__(self, bot: commands.Bot):
		self.bot = bot
		# Child of the host's logger, so output goes to the same terminal and output.log.
		self.log = logging.getLogger('voice-channel-status.overwatch')

	async def cog_load(self) -> None:
		"""Called when the extension is loaded. Start background tasks / load config here."""
		self.log.info("Overwatch extension loaded")

	async def cog_unload(self) -> None:
		"""Called when the extension is unloaded. Stop background tasks / close sessions here."""
		self.log.info("Overwatch extension unloaded")

	@group.command(name='ping', description="Check the Overwatch extension is running")
	async def ping(self, interaction: discord.Interaction) -> None:
		await interaction.response.send_message("Overwatch extension is running", ephemeral=True)

async def setup(bot: commands.Bot) -> None:
	"""A hook for the bot to register the Overwatch cog.

	Args:
		bot: The bot to add this cog to.
	"""
	await bot.add_cog(Overwatch(bot))
