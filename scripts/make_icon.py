"""Draw omni.ico (a heavy letter O). Only needed if the mark changes; requires Pillow."""

from pathlib import Path

from PIL import Image, ImageDraw

S = 1024
image = Image.new("RGBA", (S, S))
draw = ImageDraw.Draw(image)
u = S / 32
draw.rounded_rectangle((0, 0, S - 1, S - 1), 4 * u, fill="#0f1011")
draw.ellipse((5 * u, 4.5 * u, 27 * u, 27.5 * u), fill="#f3f3f1")
draw.ellipse((10.5 * u, 10 * u, 21.5 * u, 22 * u), fill="#0f1011")
sizes = [(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)]
image.resize((256, 256), Image.Resampling.LANCZOS).save(Path(__file__).with_name("omni.ico"), sizes=sizes)
