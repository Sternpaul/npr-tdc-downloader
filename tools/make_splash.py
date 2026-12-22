"""Draw assets/splash.png, shown while the exe unpacks itself. Needs Pillow."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ASSETS = Path(__file__).resolve().parent.parent / "assets"
W, H = 380, 120

im = Image.new("RGB", (W, H), "#202020")
d = ImageDraw.Draw(im)
d.rectangle((0, 0, W - 1, H - 1), outline="#4a4a4a")
icon = Image.open(ASSETS / "icon.png").convert("RGBA").resize((72, 72), Image.LANCZOS)
im.paste(icon, (24, 24), icon)
d.text((116, 34), "Tiny Desk Downloader", font=ImageFont.truetype("seguisb.ttf", 21), fill="#ffffff")
d.text((116, 64), "Starting …", font=ImageFont.truetype("segoeui.ttf", 15), fill="#b0b0b0")
im.save(ASSETS / "splash.png", optimize=True)
