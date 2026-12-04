"""Check that repository-relative Markdown links resolve to tracked files or directories."""
import posixpath
import re
import subprocess
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
# Inline links and images plus Markdown reference definitions. Ignore inline and fenced code.
TARGET = re.compile(r'(?:\]\(\s*|^\s{0,3}\[[^]]+\]:\s*)(?:<([^>]+)>|((?:\\.|[^()\s\\]|\([^()\s]*\))+))')
CODE_SPAN = re.compile(r'(\x60+).*?\1')
FENCE = re.compile(r'^ {0,3}(\x60{3,}|~{3,})')


def local_links(text):
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not line[marker.end():].strip():
                fence = None
            continue
        if marker:
            fence = marker[1]
            continue
        for match in TARGET.finditer(CODE_SPAN.sub('', line)):
            target = next(group for group in match.groups() if group is not None)
            url = urlsplit(target)
            if url.scheme == 'file' or re.match(r'^[A-Za-z]:[\\/]', target):
                yield number, target, None
            elif not url.scheme and not url.netloc and url.path:
                yield number, target, unquote(url.path).replace(r'\(', '(').replace(r'\)', ')')


def problems(root, files):
    destinations = set(files)
    for name in files:
        destinations.update(parent.as_posix() for parent in PurePosixPath(name).parents)
    for name in sorted(files):
        if not name.lower().endswith(('.md', '.mdc', '.markdown')):
            continue
        for line, target, path in local_links((root / name).read_text(encoding='utf-8-sig')):
            if path is None or posixpath.normpath(posixpath.join(posixpath.dirname(name), path)) not in destinations:
                yield f'{name}:{line}: {target}'


def main():
    files = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
    missing = list(problems(ROOT, {p for p in files if p and (ROOT / p).is_file()}))
    for item in missing:
        print(item)
    return bool(missing)


if __name__ == '__main__':
    raise SystemExit(main())
