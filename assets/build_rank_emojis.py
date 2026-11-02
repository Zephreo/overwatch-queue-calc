"""Builds one Discord emoji per competitive rank, e.g. rank_emojis/diamond2.png, plus
one per division without a number, e.g. rank_emojis/diamond.png.

Each rank emoji is the division badge with the tier's number hexagon (cut out of the
winged tier badge) in the bottom-right corner, sized so the number can still be
read at Discord's 22px inline emoji size. Division emojis are just the badge.

The images in ranks/ are Blizzard's career profile icons, the same ones OverFast
returns as 'rank_icon' and 'tier_icon' (Champion is 'Rank_UltimateTier'):
	https://static.playoverwatch.com/images/pages/career/icons/rank/Rank_<Division>Tier.<hash>.png
	https://static.playoverwatch.com/images/pages/career/icons/rank/TierDivision_<n>.<hash>.png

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

def main() -> None:
	OUTPUT_DIR.mkdir(exist_ok=True)
	for division in DIVISIONS:
		division_emoji(division).save(OUTPUT_DIR / f'{division}.png', optimize=True)
		for tier in TIERS:
			rank_emoji(division, tier).save(OUTPUT_DIR / f'{division}{tier}.png', optimize=True)
	print(f"Wrote {len(DIVISIONS) * (len(TIERS) + 1)} emojis to {OUTPUT_DIR}")

if __name__ == '__main__':
	main()
