"""Uploads rank_emojis/*.png and role_emojis/*.png as the bot's application emojis.

Application emojis belong to the bot rather than a server, so they work in every
server without using up its emoji slots. Talks to Discord's REST API directly, so
it doesn't need to start the bot.

Emojis that already exist (by name) are skipped; pass --replace to delete and
re-upload them, e.g. after rerunning build_rank_emojis.py or build_role_emojis.py.

Usage: python upload_emojis.py [--replace]  (reads DISCORD_TOKEN from .env)
"""

import asyncio
import base64
import os
import sys
from pathlib import Path
import aiohttp
from dotenv import load_dotenv

EMOJI_DIRS = [Path(__file__).resolve().parent / name for name in ('rank_emojis', 'role_emojis')]
API = 'https://discord.com/api/v10'

async def request(session: aiohttp.ClientSession, method: str, path: str, **kwargs) -> dict | None:
	"""Makes an API request, waiting out rate limits."""
	while True:
		async with session.request(method, API + path, **kwargs) as resp:
			if resp.status == 429:
				retry_after = (await resp.json()).get('retry_after', 1)
				print(f"Rate limited, waiting {retry_after}s")
				await asyncio.sleep(retry_after)
				continue
			if resp.status >= 400:
				raise RuntimeError(f"{method} {path} failed with HTTP {resp.status}: {await resp.text()}")
			return await resp.json() if resp.status != 204 else None

async def main(replace: bool) -> None:
	load_dotenv()
	token = os.getenv('DISCORD_TOKEN')
	if not token:
		raise SystemExit("DISCORD_TOKEN isn't set in .env")

	headers = {
		'Authorization': f'Bot {token}',
		'User-Agent': 'DiscordBot (https://github.com/Zephreo/status-updater, 1.0)',
	}
	async with aiohttp.ClientSession(headers=headers) as session:
		app = await request(session, 'GET', '/applications/@me')
		existing = {e['name']: e['id'] for e in (await request(session, 'GET', f"/applications/{app['id']}/emojis"))['items']}
		print(f"Application '{app['name']}' has {len(existing)} emojis")

		uploaded = skipped = 0
		for path in sorted(path for emoji_dir in EMOJI_DIRS for path in emoji_dir.glob('*.png')):
			name = path.stem
			if name in existing:
				if not replace:
					skipped += 1
					continue
				await request(session, 'DELETE', f"/applications/{app['id']}/emojis/{existing[name]}")
			image = 'data:image/png;base64,' + base64.b64encode(path.read_bytes()).decode()
			emoji = await request(session, 'POST', f"/applications/{app['id']}/emojis", json={'name': name, 'image': image})
			print(f"Uploaded {name} <:{emoji['name']}:{emoji['id']}>")
			uploaded += 1
		print(f"Done: {uploaded} uploaded, {skipped} already there")

if __name__ == '__main__':
	asyncio.run(main('--replace' in sys.argv))
