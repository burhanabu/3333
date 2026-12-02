"""Create assets/mydesk.ico. With no argument a simple blue 'MD' icon is drawn;
with an image path that picture is used instead:   python tools/make_icon.py my_logo.png"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "assets" / "mydesk.ico"


def default_icon() -> Image.Image:
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, 248, 248), radius=48, fill=(37, 99, 235, 255))
    d.rounded_rectangle((40, 150, 216, 176), radius=8, fill=(255, 255, 255, 235))      # desk top
    for x in (60, 188):
        d.rectangle((x, 176, x + 10, 214), fill=(255, 255, 255, 235))                  # desk legs
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 84)
    except OSError:
        font = ImageFont.load_default()
    d.text((128, 84), "MD", fill="white", font=font, anchor="mm")
    return img


def main() -> int:
    if len(sys.argv) > 1:
        img = Image.open(sys.argv[1]).convert("RGBA")
        side = min(img.size)
        left, top = (img.width - side) // 2, (img.height - side) // 2
        img = img.crop((left, top, left + side, top + side)).resize((256, 256), Image.LANCZOS)
    else:
        img = default_icon()
    OUT.parent.mkdir(exist_ok=True)
    img.save(OUT, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    print("Created", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
