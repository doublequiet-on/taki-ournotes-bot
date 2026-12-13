"""Prepare the frozen MewType sample artwork and fonts. Requires Pillow."""
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from PIL import Image

ROOT = Path(__file__).resolve().parent


def save(target, data):
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).replace(target)


def pixels(im):
    return sha256(im.convert("RGBA").tobytes()).hexdigest()


def fetch(target, spec):
    def matches(data):
        if "sha256" in spec:
            return sha256(data).hexdigest() == spec["sha256"]
        with Image.open(BytesIO(data)) as im:
            return list(im.size) == spec["size"] and pixels(im) == spec["pixels"]

    if target.is_file() and matches(target.read_bytes()):
        return
    req = Request(spec["url"], headers={"User-Agent": "Taki MewType support card preview"})
    with urlopen(req, timeout=60) as response:
        url = urlsplit(req.full_url)
        if url.hostname == "haneoka.org":
            release = parse_qs(url.query).get("release", [])
            served = response.headers.get("X-Haneoka-Release-Id")
            if not served or release != [served]:
                raise ValueError(f"Asset release mismatch for {target.name}: requested {release}, served {served}")
        data = response.read(48_000_001)
    if len(data) > 48_000_000:
        raise ValueError(f"Asset exceeds preview budget: {target.name}")
    if spec.get("trim"):
        with Image.open(BytesIO(data)) as im:
            buf = BytesIO()
            im.crop(im.convert("RGBA").getbbox()).save(buf, "PNG")
            data = buf.getvalue()
    if not matches(data):
        raise ValueError(f"Unexpected content for {target.name} from {spec['url']}")
    save(target, data)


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
    for rarity in gradients:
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
    sample = json.loads((ROOT / "examples/media.json").read_bytes())
    cache = ROOT / ".cache"
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(fetch, cache / name, spec) for name, spec in sample["assets"].items()]
        for job in jobs:
            job.result()
    prepare_frames(cache, sample["gradients"])


if __name__ == "__main__":
    main()
