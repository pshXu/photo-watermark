#!/usr/bin/env python3
"""
Photo Watermark CLI
- Scan given path (file or dir)
- Read EXIF DateTimeOriginal/DateTime -> use YYYY-MM-DD as watermark
- Options: font size, color, position, recursive
- Output saved into sibling subdirectory: <dirname>_watermark (under same parent)
"""

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps
import piexif

# Default font fallback: PIL has a default bitmap font if truetype not found
DEFAULT_FONT_SIZE = 36
SUPPORTED_POSITIONS = ("top-left", "top-right", "bottom-left", "bottom-right", "center")
SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".tiff", ".bmp", ".webp"}


def get_exif_date(filepath: Path):
    """Return date string YYYY-MM-DD from EXIF DateTimeOriginal/DateTime, or None."""
    try:
        exif_dict = piexif.load(str(filepath))
        # 0th or Exif IFD may contain the tags
        for ifd in ("Exif", "0th"):
            if ifd in exif_dict:
                # DateTimeOriginal is in Exif IFD (tag 36867), DateTime in 0th (tag 306)
                for tag in (piexif.ExifIFD.DateTimeOriginal, piexif.ImageIFD.DateTime):
                    if tag in exif_dict[ifd]:
                        raw = exif_dict[ifd][tag]
                        if isinstance(raw, bytes):
                            raw = raw.decode(errors="ignore")
                        # EXIF format: "YYYY:MM:DD HH:MM:SS"
                        try:
                            # normalize colons in date part
                            date_part = raw.split(" ")[0].replace(":", "-", 2)
                            dt = datetime.strptime(date_part, "%Y-%m-%d")
                            return dt.strftime("%Y-%m-%d")
                        except Exception:
                            # try parsing full string with colons
                            try:
                                dt = datetime.strptime(raw, "%Y:%m:%d %H:%M:%S")
                                return dt.strftime("%Y-%m-%d")
                            except Exception:
                                continue
    except Exception:
        # couldn't read EXIF — ignore
        pass
    return None


def fallback_file_date(filepath: Path):
    t = filepath.stat().st_mtime
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d")


def compute_output_dir(input_path: Path):
    """
    If input_path is a directory: create sibling directory named <dirname>_watermark
    Example: /a/b/photos -> /a/b/photos_watermark
    If input_path is a file: use parent directory as input dir.
    """
    if input_path.is_file():
        base_dir = input_path.parent
    else:
        base_dir = input_path
    parent = base_dir.parent
    out_name = base_dir.name + "_watermark"
    out_dir = parent / out_name
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def find_images(input_path: Path, recursive=False):
    files = []
    if input_path.is_file():
        if input_path.suffix.lower() in SUPPORTED_EXTS:
            files.append(input_path)
        return files
    # directory
    if recursive:
        for p in input_path.rglob("*"):
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS:
                files.append(p)
    else:
        for p in input_path.iterdir():
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS:
                files.append(p)
    return files


def choose_font(font_path: str, size: int):
    if font_path:
        try:
            return ImageFont.truetype(font_path, size=size)
        except Exception as e:
            print(f"Warning: cannot load font '{font_path}': {e}. Falling back to default font.")
    # Try to use a common system font fallback
    for fp in [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",  # linux
        "/Library/Fonts/Arial.ttf",  # mac
        "C:\\Windows\\Fonts\\arial.ttf",  # win
    ]:
        try:
            return ImageFont.truetype(fp, size=size)
        except Exception:
            continue
    # PIL default bitmap (size not adjustable)
    return ImageFont.load_default()


def place_text_position(img_size, text_size, position, margin=10):
    iw, ih = img_size
    tw, th = text_size
    if position == "top-left":
        return (margin, margin)
    if position == "top-right":
        return (iw - tw - margin, margin)
    if position == "bottom-left":
        return (margin, ih - th - margin)
    if position == "bottom-right":
        return (iw - tw - margin, ih - th - margin)
    if position == "center":
        return ((iw - tw) // 2, (ih - th) // 2)
    # default
    return (margin, margin)


def apply_watermark(image_path: Path, out_dir: Path, font, size, color, position, opacity=220, stroke_width=1):
    try:
        with Image.open(image_path) as im:
            # Ensure RGBA for alpha handling
            if im.mode != "RGBA":
                base = im.convert("RGBA")
            else:
                base = im.copy()

            # get date
            date_text = get_exif_date(image_path) or fallback_file_date(image_path)

            # prepare text layer
            txt = Image.new("RGBA", base.size, (255, 255, 255, 0))
            d = ImageDraw.Draw(txt)

            # font object may not honor size if default bitmap used
            try:
                text_font = font
            except Exception:
                text_font = ImageFont.load_default()

            # measure text
            # 返回文字的边界框 (x0, y0, x1, y1)
            bbox = d.textbbox((0, 0), date_text, font=text_font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]

            # position
            x, y = place_text_position(base.size, (tw, th), position)

            # draw a semi-opaque black outline for readability
            # stroke_width used if PIL version supports it
            try:
                d.text((x, y), date_text, font=text_font, fill=color + (opacity,), stroke_width=stroke_width, stroke_fill=(0, 0, 0, opacity))
            except TypeError:
                # older PIL may not support stroke_width; draw outline manually
                outline_color = (0, 0, 0, opacity)
                for ox, oy in [(-1, -1), (-1, 1), (1, -1), (1, 1)]:
                    d.text((x + ox, y + oy), date_text, font=text_font, fill=outline_color)
                d.text((x, y), date_text, font=text_font, fill=color + (opacity,))

            # composite
            out = Image.alpha_composite(base, txt)

            # Make RGB for saving in common formats (JPEG doesn't support alpha)
            if image_path.suffix.lower() in [".jpg", ".jpeg"]:
                out = out.convert("RGB")

            # create output path inside out_dir, preserving filename
            out_path = out_dir / image_path.name
            out.save(out_path)
            return True, out_path
    except Exception as e:
        return False, str(e)


def hex_to_rgb(hex_color: str):
    hex_color = hex_color.lstrip("#")
    if len(hex_color) == 3:
        hex_color = "".join([c*2 for c in hex_color])
    if len(hex_color) != 6:
        raise ValueError("Color must be like '#RRGGBB' or 'RRGGBB'")
    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)
    return (r, g, b)


def main():
    p = argparse.ArgumentParser(description="Batch watermark images with EXIF date (YYYY-MM-DD).")
    p.add_argument("path", help="Image file or directory path")
    p.add_argument("--size", "-s", type=int, default=DEFAULT_FONT_SIZE, help="Font size (default 36)")
    p.add_argument("--color", "-c", default="#FFFFFF", help="Font color in hex, e.g. #FFFFFF")
    p.add_argument("--position", "-p", choices=SUPPORTED_POSITIONS, default="bottom-right", help="Position of watermark")
    p.add_argument("--font", "-f", default=None, help="Path to .ttf font file")
    p.add_argument("--recursive", "-r", action="store_true", help="Recursively find images in subdirs")
    p.add_argument("--opacity", type=int, default=220, help="Opacity 0-255 for watermark text (default 220)")
    args = p.parse_args()

    input_path = Path(args.path).expanduser().resolve()
    if not input_path.exists():
        print("Error: input path does not exist:", input_path)
        sys.exit(2)

    out_dir = compute_output_dir(input_path)
    images = find_images(input_path, recursive=args.recursive)
    if not images:
        print("No supported image files found in", input_path)
        sys.exit(0)

    # prepare font and color
    try:
        rgb = hex_to_rgb(args.color)
    except Exception as e:
        print("Bad color:", e)
        sys.exit(2)
    font = choose_font(args.font, args.size)

    total = len(images)
    ok = 0
    for i, img in enumerate(images, start=1):
        print(f"[{i}/{total}] Processing {img.name} ...", end=" ")
        success, info = apply_watermark(img, out_dir, font, args.size, rgb, args.position, opacity=max(0, min(255, args.opacity)))
        if success:
            print("saved ->", info)
            ok += 1
        else:
            print("FAILED:", info)

    print(f"Done: {ok}/{total} images processed. Output dir: {out_dir}")


if __name__ == "__main__":
    main()
