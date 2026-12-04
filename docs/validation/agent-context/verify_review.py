"""Verify the frozen review against its original inventory and audited Git objects."""
import csv
import difflib
import hashlib
import io
import json
from collections import Counter, defaultdict
from pathlib import Path
import subprocess
from zipfile import ZipFile


def table(archive, name):
    with archive.open(name) as binary, io.TextIOWrapper(binary, encoding="utf-8-sig", newline="") as text:
        return list(csv.DictReader(text))


def git_blobs(root, names):
    # A single git process keeps verification inexpensive on Windows.
    result = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"], check=True,
                            input=("\n".join(names) + "\n").encode(), stdout=subprocess.PIPE)
    stream = io.BytesIO(result.stdout)
    records = {}
    for name in names:
        header = stream.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            raise ValueError(f"Missing audited object {name}")
        records[name] = stream.read(int(header[2]))
        if stream.read(1) != b"\n":
            raise ValueError(f"Incomplete object {name}")
    return records


def check(condition, message):
    if not condition:
        raise ValueError(message)


def verify(folder):
    original = folder / "evidence.zip"
    with ZipFile(original) as archive:
        inventory = [r for r in table(archive, "claims.csv") if r["类别"] == "E" and r["处置"] == "原行保留"]
    with ZipFile(folder / "claim-review.zip") as archive:
        reviewed = table(archive, "claims-reviewed.csv")
        files = table(archive, "files.csv")
        refs = json.loads(archive.read("references.json"))
        summary = json.loads(archive.read("summary.json"))
    check(hashlib.sha256(original.read_bytes()).hexdigest() == summary["原始证据包SHA256"], "Original archive changed")
    check(len(inventory) == len(reviewed) == summary["片段"] == 5345, "Incomplete review")
    unique = {r["文件"] for r in reviewed}
    check(set(f["文件"] for f in files) == unique and len(files) == len(unique) == 134, "File inventory differs")
    per_file = defaultdict(list)
    used = set()
    for number, (previous, row) in enumerate(zip(inventory, reviewed), 1):
        check(int(row["编号"]) == number, f"Duplicate or missing review ID {number}")
        columns = ["文件", "基线行", "片段", "章节", "原文"]
        check(all(previous[k] == row[k] for k in columns), f"Claim differs at {number}")
        check(row["依据与适用边界"].strip(), f"Missing review at {number}")
        citations = row["源码或断言引用"].splitlines()
        if row["复核判定"] in ("有直接执行证据", "原说明已用实测纠正"):
            check(citations, f"Missing evidence at {number}")
        if row["复核判定"] == "有直接执行证据" and row["当前文档处置"] == "原行保留":
            check(row["保留给读者的用途"].strip(), f"Missing reader purpose at {number}")
        per_file[row["文件"]].append(row)
        used.update(citations)
    check(used == set(refs), "Evidence index differs")
    for column, key in (("复核判定", "复核判定"), ("当前文档处置", "原文处置")):
        check(Counter(r[column] for r in reviewed) == summary[key], f"Totals differ for {column}")
    root = folder.parents[2]
    head, base = summary["核查的源码与文档提交"], summary["起始提交"]
    snapshots = {f"{base}:{path}" for path in unique}
    snapshots.update(f"{head}:{f['文件']}" for f in files if int(f["复核后 Git 字节"]))
    snapshots.update(f"{head}:{r['path']}" for r in refs.values())
    blobs = git_blobs(root, sorted(snapshots))
    for f in files:
        path = f["文件"]
        items = per_file[path]
        check(len(items) == int(f["片段"]), f"Claim count differs for {path}")
        for field in ("复核判定", "当前文档处置"):
            for value, count in Counter(row[field] for row in items).items():
                check(int(f[value]) == count, f"File subtotal differs for {path}: {value}")
        before = blobs[f"{base}:{path}"].decode("utf-8-sig").splitlines()
        after = blobs.get(f"{head}:{path}", b"").decode("utf-8-sig")
        matching = difflib.SequenceMatcher(None, before, after.splitlines(), autojunk=False).get_matching_blocks()
        kept = {a + offset for a, _, size in matching for offset in range(size)}
        for row in items:
            line = int(row["原行保留提交中的行"]) - 1
            check(0 <= line < len(before), f"Invalid original line for claim {row['编号']}")
            check(row["原文"] in before[line], f"Original line differs for claim {row['编号']}")
            if line in kept:
                expected = "原行保留"
            elif row["原文"] in after:
                expected = "原行变化，原片段仍见于该文件"
            else:
                expected = "原片段已删或改写"
            check(row["当前文档处置"] == expected, f"Disposition differs for claim {row['编号']}")
        for rev, column in ((base, "复核前 Git 字节"), (head, "复核后 Git 字节")):
            check(len(blobs.get(f"{rev}:{path}", b"")) == int(f[column]), f"File size differs for {path}")
    lines = {}
    check(len(refs) == summary["可定位引用"], "Reference count differs")
    for ref, r in refs.items():
        path = r["path"]
        if path not in lines:
            lines[path] = blobs[f"{head}:{path}"].decode("utf-8-sig").splitlines()
        n = r["line"]
        check(1 <= n <= len(lines[path]) and lines[path][n - 1].strip() == r["line_text"],
              f"Source location differs for {ref}")
    print(f"{len(reviewed)} claims, {len(files)} files, {len(used)} source references verified at {head}")


if __name__ == "__main__":
    verify(Path(__file__).resolve().parent)
