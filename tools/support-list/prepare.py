"""Prepare verified Haneoka source and artwork for the offline support list."""
from argparse import ArgumentParser
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen

from PIL import Image

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / ".cache"


def replace_file(target, data):
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(dir=target.parent, delete=False)
    temp_path = Path(tmp.name)
    try:
        with tmp:
            tmp.write(data)
        temp_path.replace(target)
    finally:
        temp_path.unlink(missing_ok=True)


def fetch(entry):
    target, url, digest = entry
    if target.is_file() and sha256(target.read_bytes()).hexdigest() == digest:
        return
    with urlopen(Request(url, headers={"User-Agent": "Taki support list preview"}), timeout=45) as res:
        data = res.read()
    actual = sha256(data).hexdigest()
    if actual != digest:
        hint = " Supply the original sample PNG with --media-dir." if target.parent == CACHE / "media" else ""
        raise ValueError(f"{target.name}: expected SHA-256 {digest}, got {actual} from {url}.{hint}")
    replace_file(target, data)


def stretch_sprite(image, size):
    half = image.width // 2

    def spans(length):
        return [(0, half, 0, half), (half, half + 1, half, length - half),
                (half, 2 * half, length - half, length)]

    layer = Image.new("RGBA", size)
    for x0, x1, left, right in spans(size[0]):
        for y0, y1, top, bottom in spans(size[1]):
            patch = image.crop((x0, y0, x1, y1))
            layer.paste(patch.resize((right - left, bottom - top), Image.Resampling.NEAREST), (left, top))
    return layer


def prepare_frames(media, gradients):
    width, height = 320, 178
    mask = stretch_sprite(Image.open(media / "FrameSquare_6px.png").convert("RGBA"), (width, height)).getchannel("A")
    outline = stretch_sprite(Image.open(media / "FormationSupportCardOutline.png").convert("RGBA"), (width+4, height+4))
    for rarity in ("SSR", "EX", "SR", "R"):
        colors = Image.new("RGBA", (width, height))
        if rarity == "EX":
            # Four corners of the existing support-specific mint frame.
            corners = Image.new("RGB", (2, 2))
            corners.putdata([(145,255,199), (159,253,227), (157,253,223), (169,251,251)])
            colors = corners.resize(colors.size, Image.Resampling.BILINEAR).convert("RGBA")
        else:
            stops = gradients[rarity]
            for y in range(height):
                pos = 1 - y / (height - 1)
                hi = min(bisect_left([stop[0] for stop in stops], pos), len(stops)-1)
                lo = max(0, hi-1)
                a, b = stops[lo], stops[hi]
                ratio = min(1, max(0, (pos-a[0])/(b[0]-a[0]))) if lo != hi else 0
                rgb = tuple(round(255 * (x + (z-x)*ratio)) for x,z in zip(a[1],b[1]))
                colors.paste(rgb, (0,y,width,y+1))
        colors.putalpha(mask)
        frame = Image.new("RGBA", outline.size)
        frame.alpha_composite(colors, (2,2))
        frame.alpha_composite(outline)

        frame.save(media / f"frame-{rarity}.png")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--media-dir", type=Path, help="directory containing original PNGs from the frozen sample")
    args = parser.parse_args()
    if args.media_dir and not args.media_dir.is_dir():
        parser.error(f"media directory does not exist: {args.media_dir}")
    upstream = json.loads((ROOT / "examples/haneoka.json").read_bytes())
    catalog = json.loads((ROOT / "examples/media.json").read_bytes())
    source = f"https://raw.githubusercontent.com/doublequiet-on/haneoka/{upstream['commit']}"
    jobs = [(CACHE / "haneoka" / name, f"{source}/{name}", digest)
            for name, digest in upstream["files"].items()]
    media = CACHE / "media"
    for name, spec in catalog["images"].items():
        url = spec.get("url") or f"https://haneoka.org{spec['path']}?release={catalog['release']}"
        if args.media_dir and (args.media_dir / name).is_file():
            url = (args.media_dir / name).resolve().as_uri()
        jobs.append((media / name, url, spec["sha256"]))
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(fetch, jobs))
    prepare_frames(media, catalog["gradients"])
    print(f"Verified {len(jobs)} files and built {len(catalog['gradients'])} rarity frames.")


if __name__ == "__main__":
    main()
