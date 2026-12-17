"""Generate RecoverX app icons (.png, .ico, and .icns on macOS)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def draw_icon(size: int = 1024) -> Image.Image:
    """Render a crisp geometric RecoverX emblem on a dark rounded-square background."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(size * 0.08)
    radius = int(size * 0.21)
    # Outer dark chassis
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(18, 22, 32, 255),
        outline=(53, 62, 82, 255),
        width=max(2, size // 64),
    )

    # Subtle inner ring glow
    inner = int(size * 0.14)
    draw.rounded_rectangle(
        [inner, inner, size - inner, size - inner],
        radius=int(radius * 0.78),
        fill=(24, 30, 44, 255),
        outline=(38, 46, 64, 255),
        width=max(1, size // 128),
    )

    cx = cy = size // 2
    # Outer blue diamond (matching RecoverX's ◈ brand mark)
    r_out = int(size * 0.27)
    outer_pts = [(cx, cy - r_out), (cx + r_out, cy), (cx, cy + r_out), (cx - r_out, cy)]
    draw.polygon(outer_pts, fill=(76, 141, 255, 255))

    # Inner dark diamond cutout
    r_mid = int(size * 0.165)
    mid_pts = [(cx, cy - r_mid), (cx + r_mid, cy), (cx, cy + r_mid), (cx - r_mid, cy)]
    draw.polygon(mid_pts, fill=(18, 22, 32, 255))

    # Bright core diamond
    r_core = int(size * 0.085)
    core_pts = [(cx, cy - r_core), (cx + r_core, cy), (cx, cy + r_core), (cx - r_core, cy)]
    draw.polygon(core_pts, fill=(130, 182, 255, 255))

    return img


def main():
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    master = draw_icon(1024)
    png_path = ASSETS_DIR / "RecoverX.png"
    master.save(png_path, format="PNG")

    ico_path = ASSETS_DIR / "RecoverX.ico"
    master.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    if sys.platform == "darwin" and shutil.which("iconutil"):
        iconset = ASSETS_DIR / "RecoverX.iconset"
        if iconset.exists():
            shutil.rmtree(iconset)
        iconset.mkdir(parents=True)
        for px in (16, 32, 128, 256, 512):
            master.resize((px, px), Image.Resampling.LANCZOS).save(iconset / f"icon_{px}x{px}.png")
            master.resize((px * 2, px * 2), Image.Resampling.LANCZOS).save(iconset / f"icon_{px}x{px}@2x.png")
        icns_path = ASSETS_DIR / "RecoverX.icns"
        subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(icns_path)], check=True)
        shutil.rmtree(iconset, ignore_errors=True)
        print(f"Generated {png_path}, {ico_path}, {icns_path}")
    else:
        print(f"Generated {png_path}, {ico_path}")


if __name__ == "__main__":
    main()
