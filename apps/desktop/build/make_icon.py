#!/usr/bin/env python3
"""Generate the deterministic OGAS desktop icon from local vector primitives."""

from pathlib import Path
import math

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent
SIZE = 512


def point(radius: float, angle: float) -> tuple[float, float]:
    return (SIZE / 2 + math.cos(angle) * radius, SIZE / 2 + math.sin(angle) * radius)


image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((8, 8, SIZE - 8, SIZE - 8), radius=110, fill="#071217", outline="#64e3d0", width=12)
draw.polygon([point(174, -math.pi / 2), point(174, 0), point(174, math.pi / 2), point(174, math.pi)], fill="#0d343a", outline="#d8b86b")
draw.ellipse((135, 135, 377, 377), outline="#64e3d0", width=18)
draw.ellipse((194, 194, 318, 318), outline="#d8b86b", width=9)
draw.line((96, 256, 416, 256), fill="#64e3d0", width=10)
draw.line((256, 96, 256, 416), fill="#d8b86b", width=6)
draw.rectangle((232, 232, 280, 280), fill="#64e3d0")

image.save(ROOT / "icon.png")
image.save(ROOT / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
