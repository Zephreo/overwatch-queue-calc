"""Looks up the exact player ID for a BattleTag from Blizzard's career page.

Blizzard's search only returns names, and many accounts share one (there are 99
'Nacho's), so a BattleTag can't always be told apart from the others with it. The
career page still takes a full BattleTag and answers with a redirect to that account's
player ID, which OverFast accepts in place of a BattleTag. Only the redirect is read;
the page itself is never downloaded.

The ID is worked out from the BattleTag, so getting one doesn't mean the account has an
Overwatch profile. Looking it up on OverFast says whether it does.
"""

import asyncio
import logging
import re
from urllib.parse import quote
import aiohttp
from .overfast import to_player_id

CAREER_URL = 'https://overwatch.blizzard.com/en-us/career/{}/'
# e.g. Location: /career/dc5faf82bc3ccaffbda721%7Cad07889e8c41caaa5552dc84f1224cb7/
PLAYER_ID_REDIRECT = re.compile(r'/career/([0-9a-f]+%7C[0-9a-f]+)/?$', re.IGNORECASE)

log = logging.getLogger('voice-channel-status.overwatch')

async def resolve_player_id(session: aiohttp.ClientSession, battletag: str) -> str | None:
	"""The player ID Blizzard redirects this BattleTag to, or None if Blizzard couldn't be asked."""
	url = CAREER_URL.format(quote(to_player_id(battletag)))
	try:
		async with session.get(url, allow_redirects=False) as resp:
			status = resp.status
			location = resp.headers.get('Location', '')
	except (aiohttp.ClientError, asyncio.TimeoutError) as e:
		log.warning(f"Couldn't ask Blizzard for {battletag}'s player ID: {e!r}")
		return None
	match = PLAYER_ID_REDIRECT.search(location)
	if match is None:
		log.warning(f"Blizzard didn't redirect {battletag} to a player ID (HTTP {status}, Location '{location}')")
		return None
	return match[1]
