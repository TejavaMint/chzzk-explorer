"""Generate a multi-resolution Chzzk-themed .ico icon for ChzzkExplorer."""

from pathlib import Path
from PIL import Image, ImageDraw


def create_icon(output_path: Path) -> None:
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded dark square background (#141517 with subtle #26292e border)
    margin = 10
    radius = 54
    draw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=radius,
        fill=(20, 21, 23, 255),
        outline=(38, 41, 46, 255),
        width=6,
    )

    # Subtle inner accent glow ring
    draw.rounded_rectangle(
        [margin + 12, margin + 12, size - margin - 12, size - margin - 12],
        radius=radius - 10,
        outline=(0, 255, 163, 45),
        width=4,
    )

    # Chzzk neon green (#00ffa3) lightning bolt / explorer symbol
    bolt = [
        (146, 44),
        (76, 138),
        (126, 138),
        (106, 212),
        (182, 114),
        (132, 114),
    ]
    draw.polygon(bolt, fill=(0, 255, 163, 255))

    # Small compass/live dot in top-right corner inside the badge
    draw.ellipse([178, 52, 206, 80], fill=(255, 43, 55, 255))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(
        output_path,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    out = root / "assets" / "app_icon.ico"
    create_icon(out)
    print(f"Created icon at {out}")
