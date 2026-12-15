"""Fetch the reviewed sample assets and build the SSR support frame. Requires Pillow."""
from zipfile import ZipFile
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
    req = Request(spec["url"], headers={"User-Agent": "Taki support card design preview"})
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
    if "zipMember" in spec:
        with ZipFile(BytesIO(data)) as archive:
            info = archive.getinfo(spec["zipMember"])
            if info.file_size > 12_000_000:
                raise ValueError(f"Unexpected font size in {target.name}")
            data = archive.read(info)
    if spec.get("trim"):
        with Image.open(BytesIO(data)) as im:
            buf = BytesIO()
            im.crop(im.convert("RGBA").getbbox()).save(buf, "PNG")
            data = buf.getvalue()
    if not matches(data):
        raise ValueError(f"Unexpected content for {target.name} from {spec['url']}")
    save(target, data)


def sliced(image, size):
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


def prepare_frame(cache, stops):
    width, height = 320, 178
    with Image.open(cache / "FrameSquare_6px.png") as src:
        mask = sliced(src.convert("RGBA"), (width, height)).getchannel("A")
    with Image.open(cache / "FormationSupportCardOutline.png") as src:
        frame = sliced(src.convert("RGBA"), (width + 4, height + 4))
    colors = Image.new("RGBA", (width, height))
    positions = [stop[0] for stop in stops]
    for y in range(height):
        pos = 1 - y / (height - 1)
        hi = min(bisect_left(positions, pos), len(stops) - 1)
        lo = max(0, hi - 1)
        a, b = stops[lo], stops[hi]
        ratio = min(1, max(0, (pos - a[0]) / (b[0] - a[0]))) if lo != hi else 0
        rgb = tuple(round(255 * (x + (z - x) * ratio)) for x, z in zip(a[1], b[1]))
        colors.paste(rgb, (0, y, width, y + 1))
    colors.putalpha(mask)
    result = Image.new("RGBA", frame.size)
    result.alpha_composite(colors, (2, 2))
    result.alpha_composite(frame)
    result.save(cache / "frame-SSR-support.png")


def main():
    cache = ROOT / ".cache"
    manifest = json.loads((ROOT / "examples/media.json").read_bytes())
    jobs = [(cache / name, spec) for name, spec in manifest["images"].items()]
    jobs += [(cache / "fonts" / name, spec) for name, spec in manifest["fonts"].items()]
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(fetch, path, spec) for path, spec in jobs]
        for future in futures:
            future.result()
    prepare_frame(cache, manifest["ssrGradient"])
    print(f"{len(jobs)} verified assets and SSR frame in {cache}")


if __name__ == "__main__":
    main()
