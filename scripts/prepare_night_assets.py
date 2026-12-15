"""Install only the SHA-256-pinned UI assets referenced by this build.

Pass a local template directory or a directory of files named by digest.
The destination is a runtime data directory. Existing releases keep their files.
"""
import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from ournotes_bot.rendering.night_assets import ASSETS, DIRECTORY


def install(source, data_dir):
    destination = data_dir / DIRECTORY
    destination.mkdir(parents=True, exist_ok=True)
    seen = set()
    for name, digest in ASSETS.items():
        if digest in seen:
            continue
        target = destination / digest
        if target.is_symlink():
            raise ValueError(f"unexpected symbolic link for {name}")
        if target.exists() and sha256(target.read_bytes()).hexdigest() == digest:
            seen.add(digest)
            continue
        if source is None:
            raise ValueError(f"missing or invalid artwork for {name}")
        by_hash = source / digest
        path = by_hash if by_hash.is_file() else source / name
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"unexpected artwork for {name}")
        temporary = None
        try:
            with NamedTemporaryFile(dir=destination, delete=False) as f:
                temporary = Path(f.name)
                f.write(raw)
            temporary.replace(target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        seen.add(digest)
    if not seen:
        raise ValueError("empty artwork index")
    print(f"verified {len(ASSETS)} UI references, {len(seen)} files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    install(args.source, args.data_dir)
