"""Builds one Discord emoji per role, e.g. role_emojis/tank.png, shown in place of T/D/S.

Each is the white role icon in a dark hexagon with a silver rim, matching the
tier hexagon in the rank emojis, so it reads on both light and dark themes.

roles/*.svg are Blizzard's role icons: tank, damage and support from OverFast's
/roles, open from the career profile's role icons. roles/*.png are 512px renders:
	magick -background none -density 1200 tank.svg -resize 512x512 tank.png

Usage: python build_role_emojis.py  (needs Pillow)
"""

import math
from pathlib import Path
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
SOURCE_DIR = HERE / 'roles'
OUTPUT_DIR = HERE / 'role_emojis'

# Same as overfast.ROLES. Output names match what cog.role_label() looks up.
ROLES = ('tank', 'damage', 'support', 'open')

SIZE = 128  # Discord's largest emoji display size
SUPERSAMPLE = 4  # The hexagon is drawn this many times larger then shrunk, for smooth edges
RIM = (219, 220, 222, 255)  # Colours sampled from the tier badge's hexagon
FILL = (38, 42, 51, 255)
FILL_SCALE = 0.86  # Size of the dark fill relative to the rim
ICON_SIZE = 62  # Longest side of the role icon

def hexagon(centre: float, radius: float) -> list[tuple[float, float]]:
	"""The corners of a pointy-topped hexagon."""
	return [(centre + radius * math.sin(math.radians(a)), centre - radius * math.cos(math.radians(a))) for a in range(0, 360, 60)]

def role_emoji(role: str) -> Image.Image:
	big = Image.new('RGBA', (SIZE * SUPERSAMPLE, SIZE * SUPERSAMPLE))
	draw = ImageDraw.Draw(big)
	centre = radius = SIZE * SUPERSAMPLE / 2
	draw.polygon(hexagon(centre, radius), fill=RIM)
	draw.polygon(hexagon(centre, radius * FILL_SCALE), fill=FILL)
	emoji = big.resize((SIZE, SIZE), Image.LANCZOS)

	icon = Image.open(SOURCE_DIR / f'{role}.png').convert('RGBA')
	icon.thumbnail((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
	emoji.alpha_composite(icon, ((SIZE - icon.width) // 2, (SIZE - icon.height) // 2))
	return emoji

def main() -> None:
	OUTPUT_DIR.mkdir(exist_ok=True)
	for role in ROLES:
		role_emoji(role).save(OUTPUT_DIR / f'{role}.png', optimize=True)
	print(f"Wrote {len(ROLES)} emojis to {OUTPUT_DIR}")

if __name__ == '__main__':
	main()
