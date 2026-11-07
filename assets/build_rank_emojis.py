"""Builds one Discord emoji per competitive rank, e.g. rank_emojis/diamond2.png, plus
one per division without a number, e.g. rank_emojis/diamond.png, and rank_emojis/unranked.png.

Each rank emoji is the division badge with the tier's number hexagon (cut out of the
winged tier badge) in the bottom-right corner, sized so the number can still be
read at Discord's 22px inline emoji size. Division emojis are just the badge. The
unranked emoji is the winged Competitive crest in solid grey.

The images in ranks/ are Blizzard's career profile icons, the same ones OverFast
returns as 'rank_icon' and 'tier_icon' (Champion is 'Rank_UltimateTier'):
	https://static.playoverwatch.com/images/pages/career/icons/rank/Rank_<Division>Tier.<hash>.png
	https://static.playoverwatch.com/images/pages/career/icons/rank/TierDivision_<n>.<hash>.png
except ranks/competitive.png, the crest from the in-game menus, which Blizzard doesn't
publish on its own. It was rendered from an SVG of the crest (checked against a 313px in-game
screenshot, which it matches to within the screenshot's noise), with the left half mirrored onto
the right so both sides match exactly. The Top 500 badge is the same crest but drawn wider, so it
can't stand in for this.

Usage: python build_rank_emojis.py  (needs Pillow)
"""

from pathlib import Path
from PIL import Image, ImageChops, ImageDraw

HERE = Path(__file__).resolve().parent
SOURCE_DIR = HERE / 'ranks'
OUTPUT_DIR = HERE / 'rank_emojis'

# Same order as overfast.DIVISIONS. Output names match cog.rank_emoji(), e.g. 'diamond2'.
DIVISIONS = ('bronze', 'silver', 'gold', 'platinum', 'emerald', 'diamond', 'master', 'grandmaster', 'champion')
TIERS = range(1, 6)

SIZE = 128  # Discord's largest emoji display size
BADGE_SIZE = 108  # Longest side of the division badge
DIVISION_BADGE_SIZE = 124  # Longest side of the badge in a division emoji, which has no number to make room for
HEXAGON_HEIGHT = 80  # Big enough for the number to read at 22px

UNRANKED_WIDTH = 124  # Width of the crest in the unranked emoji; it's wider than it's tall
UNRANKED_COLOUR = (148, 155, 164)  # Mid grey, readable on Discord's dark and light themes

# Where the number hexagon sits in the 174x80 tier badge, and its outline
# (pointy top and bottom), used to cut off the wings either side.
HEXAGON_BOX = (56, 10, 119, 80)
HEXAGON_POINTS = ((87, 10), (118, 27), (118, 63), (87, 80), (56, 63), (56, 27))

def tier_hexagon(tier: int) -> Image.Image:
	"""The numbered hexagon from the tier badge, without its wings."""
	hexagon = Image.open(SOURCE_DIR / f'tier{tier}.png').convert('RGBA').crop(HEXAGON_BOX)
	mask = Image.new('L', hexagon.size, 0)
	left, top = HEXAGON_BOX[:2]
	ImageDraw.Draw(mask).polygon([(x - left, y - top) for x, y in HEXAGON_POINTS], fill=255)
	hexagon.putalpha(ImageChops.multiply(hexagon.getchannel('A'), mask))
	return hexagon

def rank_emoji(division: str, tier: int) -> Image.Image:
	canvas = Image.new('RGBA', (SIZE, SIZE))

	badge = Image.open(SOURCE_DIR / f'{division}.png').convert('RGBA')
	scale = BADGE_SIZE / max(badge.size)
	badge = badge.resize((round(badge.width * scale), round(badge.height * scale)), Image.LANCZOS)
	# Centred horizontally, nudged up to leave room for the number.
	canvas.alpha_composite(badge, ((SIZE - badge.width) // 2, max(0, (SIZE - 22 - badge.height) // 2)))

	hexagon = tier_hexagon(tier)
	hexagon = hexagon.resize((round(hexagon.width * HEXAGON_HEIGHT / hexagon.height), HEXAGON_HEIGHT), Image.LANCZOS)
	canvas.alpha_composite(hexagon, (SIZE - hexagon.width, SIZE - hexagon.height))
	return canvas

def division_emoji(division: str) -> Image.Image:
	badge = Image.open(SOURCE_DIR / f'{division}.png').convert('RGBA')
	scale = DIVISION_BADGE_SIZE / max(badge.size)
	badge = badge.resize((round(badge.width * scale), round(badge.height * scale)), Image.LANCZOS)
	canvas = Image.new('RGBA', (SIZE, SIZE))
	canvas.alpha_composite(badge, ((SIZE - badge.width) // 2, (SIZE - badge.height) // 2))
	return canvas

def unranked_emoji() -> Image.Image:
	"""The Competitive crest in solid grey."""
	alpha = Image.open(SOURCE_DIR / 'competitive.png').getchannel('A')
	alpha = alpha.resize((UNRANKED_WIDTH, round(alpha.height * UNRANKED_WIDTH / alpha.width)), Image.LANCZOS)
	crest = Image.new('RGBA', alpha.size, UNRANKED_COLOUR)
	crest.putalpha(alpha)
	canvas = Image.new('RGBA', (SIZE, SIZE))
	canvas.alpha_composite(crest, ((SIZE - crest.width) // 2, (SIZE - crest.height) // 2))
	return canvas

def main() -> None:
	OUTPUT_DIR.mkdir(exist_ok=True)
	for division in DIVISIONS:
		division_emoji(division).save(OUTPUT_DIR / f'{division}.png', optimize=True)
		for tier in TIERS:
			rank_emoji(division, tier).save(OUTPUT_DIR / f'{division}{tier}.png', optimize=True)
	unranked_emoji().save(OUTPUT_DIR / 'unranked.png', optimize=True)
	print(f"Wrote {len(DIVISIONS) * (len(TIERS) + 1) + 1} emojis to {OUTPUT_DIR}")

if __name__ == '__main__':
	main()
