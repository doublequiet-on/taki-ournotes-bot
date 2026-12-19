"""Linux effects for the durable updater; run the installed controller as root.

L3 Input: root-owned JSON configuration, public GitHub, systemd and reviewed policy.
Output: isolated releases, bounded logs, recovery snapshots, current symlink and
read-only status including download progress; status --human uses Chinese text.
Pos: deployment backend for linux_updater; see deploy/L2.md.
Effects: HTTPS, disk writes and service control; candidate code only runs as ubuntu.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

try:
    from .offline_bundle import get_bundle, require_target, unpack_bundle, unpack_dependency_bundle, dependency_lock, KNOWLEDGE_ASSET, inspect_dependency_bundle, GITHUB_READ_API, GITHUB_REPO_ID, GITHUB_REPO_NAMES
    from .linux_updater import Deferred, Engine, LockBusy, Rejected, Release, RunResult, SHA_RE, atomic_json
except ImportError:  # Direct execution from the installed, root-owned directory.
    from offline_bundle import get_bundle, require_target, unpack_bundle, unpack_dependency_bundle, dependency_lock, KNOWLEDGE_ASSET, inspect_dependency_bundle, GITHUB_READ_API, GITHUB_REPO_ID, GITHUB_REPO_NAMES
    from linux_updater import Deferred, Engine, LockBusy, Rejected, Release, RunResult, SHA_RE, atomic_json


API = GITHUB_READ_API
GIB = 1024 ** 3
MAX_DOWNLOAD = 32 * 1024 ** 2
MAX_EXTRACTED = 256 * 1024 ** 2
MAX_OUTPUT = 2 * 1024 ** 2
# Only this closed vocabulary may leave the ephemeral candidate log.
QUERY_FAILURE_MARKER = re.compile(
    rb"^TAKI_QUERY_PREFLIGHT_FAILURE stage=(fixed_assets|catalog|ranking_index|artwork|snapshot)"
    rb" error=(TimeoutError|ChartDataError|DataError|ValueError|OSError|FileNotFoundError|"
    rb"PermissionError|HTTP403|HTTP404|HTTP429|HTTP500|HTTP502|HTTP503|HTTP504|"
    rb"ChecksumMismatch|SnapshotRejected|UnexpectedError)"
    rb"(?: request=((?:jp|intl)/(?:release|members|member-cards|cards|support-cards|songs|"
    rb"characters|bands|events|challenge|gacha|gachas|stamps|artwork|attributes|skills|leader-skills|gekisou-skills|skill-reference|items|music|music-results)))?\r?$",
    re.MULTILINE,
)
JOBS = {"test-and-package (3.10)", "test-and-package (3.12)", "offline-linux-bundle"}
READY = re.compile(r"ournotes_bot\.qq\b.*机器人 .+ 已上线")
ERROR = re.compile(r"\b(?:ERROR|CRITICAL|Traceback|ModuleNotFoundError|ImportError)\b")


def _taki_repository(repo: object) -> bool:
    return (isinstance(repo, dict) and repo.get("id") == GITHUB_REPO_ID
            and isinstance(repo.get("full_name"), str) and repo["full_name"] in GITHUB_REPO_NAMES)


def offline_ci_artifact_name(bundle_hash: str, knowledge_hash: str) -> str:
    """Identify the two exact Release archives exercised together by offline CI."""
    tested = hashlib.sha256(f"{bundle_hash}\n{knowledge_hash}\n".encode("ascii")).hexdigest()
    return "linux-offline-tested-v1-" + tested


def minimum_data_archive_bytes(data: Path, *, deadline=None) -> int:
    """Metadata-only tar lower bound shared by monitoring and release admission."""
    size, seen = 512 + 1024, set()  # data directory header and end blocks

    def unavailable(error):
        raise error

    try:
        for parent, dirs, files in os.walk(data, followlinks=False, onerror=unavailable):
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("backup estimate deadline")
            dirs[:] = [n for n in dirs if n != '.env'
                       and not (Path(parent) == data and n == 'haneoka-asset-cache')]
            size += len(dirs) * 512
            for index,name in enumerate(files):
                if deadline is not None and index % 128 == 0 and time.monotonic() >= deadline:
                    raise TimeoutError('backup estimate deadline')
                if name == '.env' or (Path(parent) == data and name == 'haneoka-asset-cache'):
                    continue
                info = (Path(parent) / name).lstat()
                size += 512
                key = (info.st_dev, info.st_ino)
                if stat.S_ISREG(info.st_mode) and key not in seen:
                    seen.add(key)
                    size += ((info.st_size + 511) // 512) * 512
        minimum = ((size + 10239) // 10240) * 10240
    except OSError as exc:
        raise Rejected("backup_preflight_unavailable") from exc
    return minimum


def backup_file_budget(config: dict) -> int:
    """Only backup tar files may opt into a larger, explicitly bounded budget."""
    value = config.get('backup_file_budget_bytes', 2 * GIB)
    if type(value) is not int or not 2 * GIB <= value <= 8 * GIB:
        raise Rejected('backup_file_budget_configuration_invalid')
    return value


def backup_keep_sets(config: dict) -> int:
    value = config.get("backup_keep_sets", 2)
    if type(value) is not int or value not in (1, 2):
        raise Rejected("backup_keep_sets_invalid")
    return value


def _check_backup_member(path: Path) -> None:
    trusted(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
        raise Rejected("backup_path_not_owned")


def _check_archive_roots(path: Path, roots: set[str]) -> None:
    """Walk headers without extracting data. Require payloads and the tar end marker."""
    with path.open("rb") as stream, tarfile.open(fileobj=stream, mode="r:") as archive:
        for member in archive:
            if member.isfile() and member.size:
                roots = {root for root in roots if not member.name.startswith(root + "/")}
        stream.seek(archive.offset)
        if roots or stream.read(1024) != bytes(1024):
            raise Rejected("backup_archive_incomplete")


def knowledge_bundle_spec(config: dict):
    if 'knowledge_bundle' not in config:
        return None
    value = config['knowledge_bundle']
    if value == {'mode': 'release'}:
        return value
    if (not isinstance(value, dict) or set(value) != {'commit', 'sha256'}
            or not isinstance(value['commit'], str) or not re.fullmatch(r'[a-f0-9]{40}', value['commit'])
            or not isinstance(value['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', value['sha256'])):
        raise Rejected('knowledge_bundle_configuration_invalid')
    return value


def fingerprints(root: Path, paths: list[str]) -> dict[str, str]:
    result = {}
    for value in paths:
        relative = PurePosixPath(value)
        if relative.is_absolute() or ".." in relative.parts or "\\" in value:
            raise Rejected("invalid_compatibility_path")
        path = root.joinpath(*relative.parts)
        if path.is_symlink() or (path.exists() and path.resolve() != path):
            raise Rejected("compatibility_path_symlink")
        raw = path.read_bytes().replace(b"\r\n", b"\n") if path.is_file() else None
        result[value] = hashlib.sha256(raw).hexdigest() if raw is not None else "absent"
    return result


def directory_bytes(root: Path) -> int:
    total = entries = 0
    for parent, dirs, files in os.walk(root, followlinks=False):
        entries += len(dirs) + len(files)
        if entries > 50000:
            raise Rejected("candidate_file_limit")
        for name in files:
            try:
                info = (Path(parent) / name).lstat()
            except FileNotFoundError:  # pip atomically moves temporary files.
                continue
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
            if total > 2 * GIB:
                return total
    return total


def trusted(path: Path, *, directory: bool = False) -> None:
    """Reject symlinked or application-writable controller configuration/state."""
    for item in (path, *path.parents):
        mode = item.lstat()
        if stat.S_ISLNK(mode.st_mode) or mode.st_uid != 0 or mode.st_mode & 0o022:
            raise Rejected("controller_path_not_trusted")
    if directory and not path.is_dir():
        raise Rejected("controller_directory_missing")


def tree_digest(root: Path) -> str:
    """Digest shipped code, excluding runtime/build products; never follow links."""
    excluded = {"data", ".git", ".venv", "venv", "build", "dist"}
    digest = hashlib.sha256()
    for parent, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not d.endswith(".egg-info")
                         and (Path(parent) != root or d not in excluded))
        for name in dirs + sorted(files):
            path = Path(parent) / name
            if path.is_symlink():
                raise Rejected("code_contains_symlink")
            if path.is_file() and name != ".env" and not name.endswith(".pyc"):
                digest.update(path.relative_to(root).as_posix().encode() + b"\0")
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
                digest.update(b"\0")
    return digest.hexdigest()


def environment_digest(root: Path) -> str:
    """Pin installed files and symlink targets without following external links."""
    digest = hashlib.sha256()
    for parent, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(dirs + files):
            path = Path(parent) / name
            digest.update(path.relative_to(root).as_posix().encode() + b"\0")
            if path.is_symlink():
                digest.update(b"link:" + os.readlink(path).encode())
            elif path.is_file() and not name.endswith(".pyc"):
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
            digest.update(b"\0")
    return digest.hexdigest()


def freeze_release(root: Path) -> None:
    """After testing, give ubuntu read/execute access while root owns code/venv."""
    os.chown(root, 0, 0)
    root.chmod(0o755)
    for folder in (root / "code", root / "venv"):
        for parent, dirs, files in os.walk(folder, followlinks=False):
            for path in (Path(parent), *(Path(parent) / n for n in dirs + files)):
                os.chown(path, 0, 0, follow_symlinks=False)
                if not path.is_symlink():
                    executable = path.is_dir() or bool(path.stat().st_mode & 0o111)
                    path.chmod(0o755 if executable else 0o644)


def _sealed_identity(path: Path) -> tuple[int, ...]:
    info = path.lstat()
    link = stat.S_ISLNK(info.st_mode)
    if info.st_uid != 0 or (not link and info.st_mode & 0o022):
        raise Rejected("candidate_tree_not_sealed")
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _sealed_tree(root: Path) -> str:
    """Check ownership and pin inode metadata, without rereading file contents."""
    if root.is_symlink() or not root.is_dir():
        raise Rejected("candidate_tree_not_sealed")
    digest = hashlib.sha256()
    digest.update(repr(_sealed_identity(root)).encode("ascii"))

    def unreadable(error):
        raise error

    for parent, dirs, files in os.walk(root, followlinks=False, onerror=unreadable):
        dirs.sort()
        for name in sorted(dirs + files):
            path = Path(parent) / name
            digest.update(os.fsencode(path.relative_to(root)))
            digest.update(b"\0")
            digest.update(repr(_sealed_identity(path)).encode("ascii"))
    return digest.hexdigest()


@dataclass
class _SwitchProof:
    release: Release
    backup: str
    manifest: dict
    combination: tuple[Path, dict] | None
    trees: tuple[tuple[Path, str], ...]
    identities: tuple[tuple[Path, tuple[int, ...]], ...]
    checked: bool = False


def extract_archive(archive: Path, target: Path, expected_commit: str | None = None) -> None:
    """Extract only regular files/directories below a single GitHub archive root."""
    with tarfile.open(archive, "r:gz") as stream:
        members = []
        roots, names, total = set(), set(), 0
        for item in stream:
            members.append(item)
            if len(members) > 20000:
                raise Rejected("archive_entry_limit")
            path = PurePosixPath(item.name)
            if (path.is_absolute() or ".." in path.parts or "\\" in item.name
                    or not path.parts or not (item.isfile() or item.isdir())):
                raise Rejected("unsafe_archive_member")
            roots.add(path.parts[0])
            relative = PurePosixPath(*path.parts[1:])
            if relative.as_posix() == ".":
                continue
            if relative in names or any(p in {".git", ".env"} for p in relative.parts):
                raise Rejected("unsafe_archive_member")
            names.add(relative)
            total += item.size
            if total > MAX_EXTRACTED or item.size < 0:
                raise Rejected("archive_size_limit")
        if len(roots) != 1:
            raise Rejected("archive_multiple_roots")
        if expected_commit is not None and roots != {"taki-ournotes-bot-" + expected_commit}:
            raise Rejected("archive_commit_mismatch")
        target.mkdir(mode=0o755)
        for item in members:
            relative = PurePosixPath(*PurePosixPath(item.name).parts[1:])
            if relative.as_posix() == ".":
                continue
            destination = target.joinpath(*relative.parts)
            if item.isdir():
                destination.mkdir(parents=True, exist_ok=True, mode=0o755)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                with stream.extractfile(item) as source, destination.open("xb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
                destination.chmod(0o755 if item.mode & 0o111 else 0o644)


def run_bounded(argv: list[str], *, timeout: int = 120, log: Path | None = None,
                budget_root: Path | None = None, budget_file: Path | None = None,
                success_codes: tuple[int, ...] = (0,),
                file_budget_bytes: int | None = None) -> str:
    """Drain output with a fixed memory/log cap and kill timed-out process groups."""
    if budget_file is not None and (budget_root is None or budget_file.parent != budget_root):
        raise ValueError("Budget file must belong to its budget directory")
    if file_budget_bytes is not None:
        if budget_file is None:
            raise ValueError("A custom file budget requires a budget file")
        file_budget_bytes = backup_file_budget({'backup_file_budget_bytes': file_budget_bytes})
    else:
        file_budget_bytes = 2 * GIB

    def over_budget():
        if budget_root is None:
            return False
        if budget_file is None:
            used = directory_bytes(budget_root)
        else:
            used = budget_file.stat().st_size if budget_file.exists() else 0
        return used > file_budget_bytes or shutil.disk_usage(budget_root).free < 2 * GIB

    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, start_new_session=True,
                               env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"})
    result = bytearray()
    selector = selectors.DefaultSelector()
    os.set_blocking(process.stdout.fileno(), False)
    selector.register(process.stdout, selectors.EVENT_READ)
    deadline = time.monotonic() + timeout
    next_budget_check = 0
    failure = None
    try:
        while selector.get_map() or process.poll() is None:
            if time.monotonic() >= deadline:
                failure = "command_timeout"
                break
            for key, _ in selector.select(timeout=0.2):
                block = os.read(key.fd, 65536)
                if not block:
                    selector.unregister(key.fileobj)
                    continue
                room = MAX_OUTPUT - len(result)
                result.extend(block[:max(0, room)])
                if len(block) > room:
                    failure = "command_output_limit"
                    break
            if failure:
                break
            if budget_root is not None and time.monotonic() >= next_budget_check:
                next_budget_check = time.monotonic() + 1
                if over_budget():
                    failure = "candidate_disk_budget"
                    break
    finally:
        # Kill leaked children even after their direct parent has exited.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=10)
        selector.close()
        process.stdout.close()
        if log is not None:
            log.write_bytes(result)
    # A fast writer can finish between periodic checks; inspect its final size.
    if failure is None and over_budget():
        failure = "candidate_disk_budget"
    if failure or process.returncode not in success_codes:
        raise Rejected(failure or "command_failed")
    return result.decode("utf-8", "replace")


class LinuxBackend:
    def __init__(self, config: dict):
        self.config = config
        self.backup_file_budget_bytes = backup_file_budget(config)
        self.backup_keep_sets = backup_keep_sets(config)
        self.koishi = None
        if config.get('runtime_mode') == 'koishi':
            try:
                from .koishi_control import KoishiControl
            except ImportError:
                from koishi_control import KoishiControl
            self.koishi = KoishiControl(self)
        self.base = Path(config["base"])
        self.state = Path(config["state_dir"])
        self.baseline = Release(**config["baseline"])
        self.releases = self.base / "releases"
        self.manifests = self.state / "releases"
        self.logs = self.state / "logs"
        self.backups = self.state / "backups"
        self.run = run_bounded
        self.clock, self.sleep = time.monotonic, time.sleep
        self.health_seconds = int(config.get("health_seconds", 120))
        self.stable_seconds = int(config.get("stable_seconds", 20))
        self.started_at = None
        self._published_ci_run: tuple[str, int] | None = None
        self._prepared_release: Release | None = None
        self._switch_proof: _SwitchProof | None = None
        for folder in (self.manifests, self.logs, self.backups):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _json(self, url: str) -> dict:
        try:
            request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                "User-Agent": "Taki-public-main-updater", "X-GitHub-Api-Version": "2022-11-28"})
            deadline, raw = time.monotonic() + 60, bytearray()
            with urllib.request.urlopen(request, timeout=30) as response:
                while block := response.read(65536):
                    raw.extend(block)
                    if len(raw) > MAX_OUTPUT or time.monotonic() > deadline:
                        raise ValueError("response limit")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError("object expected")
            return result
        except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException) as exc:
            raise Deferred("github_unavailable") from exc

    def resolve_main(self) -> str:
        sha = self._json(API + "/git/ref/heads/main").get("object", {}).get("sha", "")
        if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
            raise Deferred("invalid_main_sha")
        return sha

    @staticmethod
    def _main_checks_run(run: dict, commit: str) -> bool:
        return (isinstance(run, dict) and run.get("head_sha") == commit and run.get("head_branch") == "main"
                and run.get("event") == "push" and run.get("name") == "Checks"
                and run.get("path") == ".github/workflows/checks.yml")

    def _sole_ci_run(self, commit: str, candidate: dict) -> dict:
        # GitHub creates a separate check suite for each workflow run.
        suites = self._json(API + f"/commits/{commit}/check-suites?per_page=2")
        rows = suites.get("check_suites")
        if type(suites.get("total_count")) is not int or suites["total_count"] != 1 or not isinstance(rows, list) or len(rows) != 1:
            raise Deferred("ci_missing")
        suite = rows[0]
        if (not isinstance(suite, dict) or suite.get("id") != candidate["check_suite_id"]
                or suite.get("head_sha") != commit or suite.get("head_branch") != "main"
                or not _taki_repository(suite.get("repository"))
                or (suite.get("app") or {}).get("slug") != "github-actions"):
            raise Deferred("ci_missing")
        current = self._json(API + f"/actions/runs/{candidate['id']}")
        if (not self._main_checks_run(current, commit)
                or not _taki_repository(current.get("repository"))
                or not _taki_repository(current.get("head_repository"))
                or any(current.get(k) != candidate[k] for k in ("id", "check_suite_id", "workflow_id", "run_number"))
                or type(current.get("run_attempt")) is not int or current["run_attempt"] <= 0
                or (current.get("status"), current.get("conclusion")) != (suite.get("status"), suite.get("conclusion"))):
            raise Deferred("ci_missing")
        return current

    def check_ci(self, commit: str) -> None:
        self._published_ci_run = None
        if not SHA_RE.fullmatch(commit):
            raise Rejected("invalid_commit")
        result = self._json(API + "/actions/workflows/checks.yml/runs?branch=main&event=push&head_sha=" + commit + "&per_page=100")
        runs = [run for run in result.get("workflow_runs", []) if self._main_checks_run(run, commit)]
        candidate = None
        if runs:
            run = max(runs, key=lambda value: (value.get("run_number", 0), value.get("run_attempt", 0)))
        elif type(result.get("total_count")) is int and result["total_count"] == 0 and result.get("workflow_runs") == []:
            recent = self._json(API + "/actions/workflows/checks.yml/runs?per_page=10")
            matches = [r for r in recent.get("workflow_runs", []) if self._main_checks_run(r, commit)]
            if len(matches) != 1:
                raise Deferred("ci_missing")
            candidate = matches[0]
            if (not _taki_repository(candidate.get("repository"))
                    or any(type(candidate.get(k)) is not int or candidate[k] <= 0
                           for k in ("id", "check_suite_id", "workflow_id", "run_number"))):
                raise Deferred("ci_missing")
            run = self._sole_ci_run(commit, candidate)
        else:
            raise Deferred("ci_missing")
        if not _taki_repository(run.get("repository")) or not _taki_repository(run.get("head_repository")):
            raise Deferred("ci_missing")
        if run.get("status") != "completed":
            raise Deferred("ci_pending")
        if run.get("conclusion") != "success":
            raise Rejected("ci_failed")
        run_id, attempt = run.get("id"), run.get("run_attempt")
        if type(run_id) is not int or type(attempt) is not int:
            raise Deferred("ci_invalid_run")
        jobs = self._json(API + f"/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
        rows = jobs.get("jobs", [])
        if jobs.get("total_count", 101) > 100:
            raise Deferred("ci_job_limit")
        found = {job.get("name"): job for job in rows}
        required_jobs = JOBS | ({'koishi-combination'} if self.koishi else set())
        if not required_jobs.issubset(found):
            raise Rejected("ci_required_jobs_missing")

        def succeeded(name):
            job = found.get(name, {})
            return (job.get("head_sha") == commit and job.get("run_id") == run_id
                    and job.get("status") == "completed" and job.get("conclusion") == "success")

        if not all(succeeded(name) for name in required_jobs):
            raise Rejected("ci_required_job_failed")
        if candidate is not None:
            current = self._sole_ci_run(commit, candidate)
            if (current["run_attempt"] != attempt or current.get("status") != "completed"
                    or current.get("conclusion") != "success"):
                raise Deferred("ci_pending")
        if succeeded("publish-linux-bundle"):
            self._published_ci_run = (commit, run_id)

    def ready_successor(self, commit: str, blocked: set[str]) -> str | None:
        # Only a ready newer main supersedes a prepared candidate.
        try:
            latest = self.resolve_main()
            if latest == commit or latest in blocked:
                return None
            self.check_ci(latest)
            if self._published_ci_run is None or self._published_ci_run[0] != latest:
                return None
            relation = self._json(API + f"/compare/{commit}...{latest}?per_page=1")
            base = relation.get("merge_base_commit")
            if relation.get("status") == "ahead" and isinstance(base, dict) and base.get("sha") == commit:
                return latest
        except (Deferred, Rejected):
            pass
        return None

    def watch_ready(self, engine: Engine) -> RunResult:
        """Check GitHub readiness and wake the normal updater once per released SHA."""
        state = engine.load_state()
        if not state or state.get("paused") or state.get("transaction"):
            return RunResult("watch_idle")
        unit = self.run(["/usr/bin/systemctl", "show", "taki-updater.service",
                         "--property=ActiveState", "--value"], timeout=10).strip()
        if unit != "inactive":
            return RunResult("watch_idle")
        try:
            result = self._json(API + "/actions/workflows/checks.yml/runs?"
                                "branch=main&event=push&status=success&per_page=1")
            rows = result.get("workflow_runs")
            run = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
            head = run.get("head_sha")
            if (not isinstance(head, str) or not SHA_RE.fullmatch(head)
                    or run.get("head_branch") != "main" or run.get("event") != "push"
                    or run.get("status") != "completed" or run.get("conclusion") != "success"
                    or run.get("name") != "Checks" or run.get("path") != ".github/workflows/checks.yml"):
                return RunResult("watch_idle")
            retry = state.get("download_retries", {}).get(head)
            if (head == state["current"]["commit"] or head in state["failed"]
                    or (retry and retry["after"] > time.time())):
                return RunResult("watch_idle", head)
            receipt = self.runtime_directory() / "release-wakeup.json"
            if receipt.exists() or receipt.is_symlink():
                trusted(receipt)
                if receipt.stat().st_size > 256:
                    raise Rejected("release_wakeup_receipt_invalid")
                if json.loads(receipt.read_text()).get("commit") == head:
                    return RunResult("watch_idle", head)
            if self.resolve_main() != head:
                return RunResult("watch_idle", head)
            self.check_ci(head)
            if self._published_ci_run is None or self._published_ci_run[0] != head:
                return RunResult("watch_idle", head)
        except (Deferred, Rejected) as exc:
            return RunResult("deferred", reason=exc.code)
        self.run(["/usr/bin/systemctl", "start", "--no-block", "taki-updater.service"], timeout=15)
        atomic_json(receipt, {"commit": head})
        return RunResult("watch_triggered", head)

    def _offline_ci_run(self, commit: str, bundle_hash: str, knowledge) -> int | None:
        # Keep the host tests for base-only installs and releases without exact CI evidence.
        if self._published_ci_run is None or self._published_ci_run[0] != commit or knowledge is None:
            return None
        _, run_id = self._published_ci_run
        name = offline_ci_artifact_name(bundle_hash, knowledge["resolved_spec"]["sha256"])
        try:
            result = self._json(API + f"/actions/runs/{run_id}/artifacts?name={name}&per_page=2")
        except Deferred:
            return None
        artifacts = result.get("artifacts")
        if result.get("total_count") != 1 or not isinstance(artifacts, list) or len(artifacts) != 1:
            return None
        artifact = artifacts[0]
        if not isinstance(artifact, dict) or artifact.get("name") != name or artifact.get("expired") is not False:
            return None
        run = artifact.get("workflow_run")
        if (isinstance(run, dict) and run.get("id") == run_id
                and run.get("head_sha") == commit and run.get("head_branch") == "main"):
            return run_id
        return None

    def _transaction_switch_proof(self, release: Release) -> _SwitchProof | None:
        proof = self._switch_proof
        if proof is None or proof.release != release:
            return None
        transaction = json.loads((self.state / "state.json").read_text()).get("transaction")
        if (transaction and transaction.get("phase") in {"activating", "starting", "checking_health"}
                and transaction.get("commit") == release.commit
                and transaction.get("candidate") == asdict(release)
                and transaction.get("backup") == proof.backup):
            return proof
        return None

    def _verified_switch(self, release: Release) -> _SwitchProof | None:
        proof = self._transaction_switch_proof(release)
        if proof is None or not proof.checked:
            return None
        if any(path.resolve(strict=True) != path or _sealed_identity(path) != identity
               for path, identity in proof.identities):
            raise Rejected("candidate_changed_since_preverification")
        return proof

    def _manifest(self, release: Release) -> dict:
        if release == self.baseline:
            for path in (Path(release.code_dir), Path(release.venv_dir)):
                if path.resolve() != path:
                    raise Rejected("baseline_path_not_canonical")
            if tree_digest(Path(release.code_dir)) != self.config["baseline_digest"]:
                raise Rejected("baseline_code_drift")
            return {"release": asdict(release), "digest": self.config["baseline_digest"]}
        expected = Release(release.commit, str(self.releases / release.commit / "code"),
                           str(self.releases / release.commit / "venv"))
        if release != expected:
            raise Rejected("release_path_not_allowed")
        for path in (Path(release.code_dir), Path(release.venv_dir)):
            if path.resolve() != path or path.is_symlink():
                raise Rejected("release_path_not_canonical")
        proof = self._verified_switch(release)
        if proof is not None:
            return proof.manifest
        try:
            record = json.loads((self.manifests / (release.commit + ".json")).read_text())
        except (OSError, ValueError) as exc:
            raise Rejected("release_manifest_missing") from exc
        if (record.get("release") != asdict(release) or record.get("owner") != "taki-linux-updater-v1"
                or record.get("prepared") is not True):
            raise Rejected("release_manifest_mismatch")
        if record.get("digest") != tree_digest(Path(release.code_dir)):
            raise Rejected("release_code_drift")
        if record.get("environment_digest") != environment_digest(Path(release.venv_dir)):
            raise Rejected("release_environment_drift")
        return record

    def current_release(self) -> Release:
        pointer = self.base / "current"
        if not pointer.is_symlink():
            raise Rejected("current_not_symlink")
        code = str(pointer.resolve(strict=True))
        release = self.baseline if code == self.baseline.code_dir else Release(
            Path(code).parent.name, code, str(Path(code).parent / "venv"))
        self._manifest(release)
        return release

    @staticmethod
    def _query_log_identity(path: Path):
        try:
            st = path.lstat()
            if stat.S_ISREG(st.st_mode):
                return st.st_ino, st.st_mtime_ns, st.st_size
        except OSError:
            pass
        return None

    def _record_query_preflight_failure(self, release: Release, failure: Exception,
                                       log: Path, previous_log) -> None:
        record = {
            "version": 1, "commit": release.commit,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "step": "query-assets",
            "reason": failure.code if isinstance(failure, Rejected) else "command_failed",
        }
        # A command that never started must not pick up evidence from an earlier attempt.
        identity = self._query_log_identity(log)
        if identity is not None and identity != previous_log and identity[2] <= MAX_OUTPUT:
            try:
                with log.open("rb") as stream:
                    output = stream.read(MAX_OUTPUT)
            except OSError:
                output = b""
            for match in QUERY_FAILURE_MARKER.finditer(output):
                record["stage"], record["error"] = (v.decode("ascii") for v in match.group(1, 2))
                if match.group(3) is not None:
                    record["request"] = match.group(3).decode("ascii")
                else:
                    record.pop("request", None)
        # Bounded to the latest failure; candidate retention only removes per-SHA logs.
        try:
            atomic_json(self.state / "query-assets-last-failure.json", record)
        except OSError:
            print("query-assets failure summary could not be saved", file=sys.stderr)

    def _sandbox(self, release: Release, argv: list[str], step: str, *, offline: bool = True,
                 note_cache: bool = False, query_cache: bool = False):
        root = Path(release.code_dir).parent
        runtime_seconds = 1800 if step == "install" else 900
        unit = "taki-prepare-" + release.commit + "-" + step
        cache = self.base / "data/game-assets"
        writable = str(root) + (" " + str(cache) if note_cache or query_cache else "")
        if query_cache:
            writable += " " + str(self.base / "data/haneoka-asset-cache")
        options = ["/usr/bin/systemd-run", "--quiet", "--wait", "--pipe", "--collect", "--unit=" + unit,
            "-p", "User=ubuntu", "-p", "Group=ubuntu", "-p", "NoNewPrivileges=yes",
            "-p", "ProtectSystem=strict", "-p", "ProtectHome=tmpfs",
            "-p", "BindPaths=" + writable, "-p", "ReadWritePaths=" + writable,
            "-p", "TemporaryFileSystem=/tmp:rw,size=256M /var/tmp:rw,size=64M",
            "-p", "PrivateDevices=yes", "-p", "UMask=0077",
            "-p", "SystemCallFilter=~ptrace process_vm_readv process_vm_writev",
            "-p", "MemoryMax=768M", "-p", "CPUQuota=50%", "-p", "Nice=10",
            "-p", "TasksMax=64", "-p", "RuntimeMaxSec=" + str(runtime_seconds), "-p", "KillMode=control-group",
            "-p", "WorkingDirectory=" + release.code_dir]
        if offline:
            options += ["-p", "PrivateNetwork=yes"]
        knowledge = knowledge_bundle_spec(self.config) is not None
        if knowledge:
            # ORT's cpuinfo library aborts when /proc/cpuinfo is inaccessible.
            # An empty read-only tmpfs exposes only this non-secret hardware file,
            # never host process IDs, environ, fd, maps or mount information.
            cpuinfo = self._sandbox_cpuinfo()
            options += ['-p', 'TemporaryFileSystem=/proc:ro,size=1M',
                        '-p', 'BindReadOnlyPaths='+str(cpuinfo)+':/proc/cpuinfo']
        # One list assignment avoids resetting an earlier InaccessiblePaths list.
        # ProtectHome still hides all other shared data; expose only the artwork cache.
        hidden = ([] if knowledge else ["/proc"]) + ["-/run/user", "-/run/dbus"] + [
            "-" + p for p in self.config.get("credential_paths", [])
            if not ((note_cache or query_cache) and Path(p) == self.base / "data")]
        options += ["-p", "InaccessiblePaths=" + " ".join(hidden)]
        env = ["/usr/bin/env", "-i", "PATH=" + release.venv_dir + "/bin:/usr/bin:/bin",
            "HOME=" + str(root / "home"), "TMPDIR=" + str(root / "tmp"), "LANG=C.UTF-8",
            "PYTHONPATH=" + release.code_dir + "/src", "PYTHONDONTWRITEBYTECODE=1",
            "QQ_APP_ID=", "QQ_APP_SECRET=", "AI_API_KEY=", "OURNOTES_UPDATE_NOTICES=0",
            "XDG_DATA_HOME=" + str(root / "test-data"), "PIP_NO_INDEX=1", "PIP_NO_INPUT=1", "PIP_DISABLE_PIP_VERSION_CHECK=1",
            "PIP_NO_CACHE_DIR=1", "OURNOTES_CACHE_FILE=" + str(root / "test-data/cache.json"),
            "OURNOTES_AI_QUOTA_FILE=" + str(root / "test-data/quota.json"),
            "OURNOTES_AI_METRICS_FILE=" + str(root / "test-data/metrics.json")]
        log = self.logs / (release.commit + "-" + step + ".log")
        previous_query_log = self._query_log_identity(log) if step == "query-assets" else None
        try:
            self.run(options + env + argv, timeout=runtime_seconds + 50, log=log, budget_root=root)
        except Exception as failure:
            if step == "query-assets":
                self._record_query_preflight_failure(release, failure, log, previous_query_log)
            # Killing systemd-run alone does not terminate its transient service.
            try:
                self.run(["/usr/bin/systemctl", "stop", unit + ".service"], timeout=30)
            except Rejected:
                pass  # Already collected units also return nonzero.
            raise

    def _sandbox_cpuinfo(self):
        directory = self.state/'sandbox-hardware'
        directory.mkdir(mode=0o700,exist_ok=True)
        trusted(directory,directory=True)
        path = directory/'cpuinfo'
        if path.exists() or path.is_symlink():
            trusted(path)
        raw = Path('/proc/cpuinfo').read_bytes()
        if not raw or len(raw)>1024*1024:
            raise Rejected('sandbox_cpuinfo_invalid')
        with tempfile.NamedTemporaryFile(dir=directory,delete=False) as f:
            f.write(raw);f.flush();os.fsync(f.fileno());temporary=Path(f.name)
        temporary.chmod(0o444);temporary.replace(path)
        return path

    def _preparation_step(self, commit: str, step: str) -> None:
        """Persist the download/execution boundary under the engine's lock."""
        path = self.state / "state.json"
        state = json.loads(path.read_text())
        transaction = state.get("transaction")
        if not transaction or transaction.get("commit") != commit or transaction.get("phase") != "preparing":
            raise Rejected("preparation_transaction_changed")
        transaction["preparation_step"] = step
        state["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        atomic_json(path, state, mode=0o644)

    def prepare(self, commit: str) -> Release:
        self._prepared_release = None
        self._switch_proof = None
        if not SHA_RE.fullmatch(commit):
            raise Rejected("invalid_commit")
        self._quiesce_preparations()
        if shutil.disk_usage(self.releases).free < 4 * GIB:
            raise Rejected("insufficient_free_disk")
        root = self.releases / commit
        if root.exists() or root.is_symlink():
            self._discard_candidate(commit)
        root.mkdir(mode=0o755)
        release = Release(commit, str(root / "code"), str(root / "venv"))
        atomic_json(self.manifests / (commit + ".json"), {"owner": "taki-linux-updater-v1", "release": asdict(release), "prepared": False})
        require_target()
        self._preparation_step(commit, "downloading")
        bundle, bundle_hash = get_bundle(self.state / "bundle-cache", commit,
                                        lambda suffix: self._json(API + suffix))
        # Keep all public artifact transfers inside the resumable download phase.
        # Candidate code has not run; interruption may safely retry these caches.
        if self.koishi:
            self.koishi.prefetch(commit)
        if knowledge_bundle_spec(self.config) == {'mode': 'release'}:
            self._knowledge_archive(commit)
        self._preparation_step(commit, "offline_preparation")
        payload = root / "payload"
        unpack_bundle(bundle, payload, commit, bundle_hash)
        extract_archive(payload / "source.tar.gz", Path(release.code_dir), commit)
        digest = tree_digest(Path(release.code_dir))
        # Reject known-incompatible source before downloading dependencies or
        # running candidate build code. Verify again after complete preparation.
        self._check_reviewed_fingerprints(self.current_release(), release)
        knowledge = self._prepare_knowledge_payload(release)
        for directory in ("venv", "home", "tmp", "test-data"):
            (root / directory).mkdir(mode=0o700)
        self.run(["/usr/bin/chown", "-R", "ubuntu:ubuntu", str(root)], timeout=60)
        python = str(Path(release.venv_dir) / "bin/python")
        self._sandbox(release, ["/usr/bin/python3.12", "-m", "venv", release.venv_dir], "venv", offline=True)
        self._sandbox(release, [python, "-m", "pip", "install", "--no-index",
            "--find-links", str(payload / "wheelhouse"), "--require-hashes", "--no-deps",
            "-r", str(payload / "requirements.lock")], "install", offline=True)
        if knowledge is not None:
            extra = root / 'knowledge-payload'
            self._sandbox(release, [python, '-m', 'pip', 'install', '--no-index',
                '--find-links', str(extra/'wheelhouse'), '--require-hashes', '--no-deps',
                '-r', str(extra/'requirements.lock')], 'knowledge-install', offline=True)
            roots = knowledge['roots']
            self._sandbox(release, [python, '-I', '-c',
                'import importlib.metadata as m,json; import onnxruntime,tokenizers,numpy; '
                'assert {k:m.version(k) for k in '+repr(list(roots))+'} == '+repr(roots)],
                'knowledge-imports', offline=True)
        self._sandbox(release, [python, "-I", "scripts/check_installed_query_upgrade.py"], "installed", offline=True)
        self._sandbox(release, [python, "-m", "pip", "check"], "dependencies", offline=True)
        offline_ci_run = self._offline_ci_run(commit, bundle_hash, knowledge)
        if offline_ci_run is None:
            self._sandbox(release, [python, "-B", "-m", "unittest", "discover", "-s", "tests", "-q"], "tests", offline=True)
        self._sandbox(release, [python, "-B", "-m", "ournotes_bot.main", "--help"], "help", offline=True)
        self._sandbox(release, [python, "-m", "pip", "wheel", ".", "--no-deps", "--no-build-isolation", "-w", "dist"], "wheel", offline=True)
        self._sandbox(release, [python, "-c", "from setuptools.build_meta import build_sdist; build_sdist('dist')"], "sdist", offline=True)
        self._sandbox(release, [python, "scripts/check_release_artifact.py", "dist"], "artifacts", offline=True)
        self._prepare_note_assets(release)
        self._prepare_query_assets(release)
        if tree_digest(Path(release.code_dir)) != digest:
            raise Rejected("candidate_source_changed")
        freeze_release(root)
        record = {"owner": "taki-linux-updater-v1", "release": asdict(release),
                    "digest": digest, "environment_digest": environment_digest(Path(release.venv_dir)),
                    "bundle_sha256": bundle_hash, "prepared": True}
        record["offline_validation"] = ({"source": "github_actions", "run_id": offline_ci_run}
                                        if offline_ci_run is not None else {"source": "host"})
        if knowledge is not None:
            record['knowledge_bundle'] = dict(knowledge.get('resolved_spec', knowledge_bundle_spec(self.config)), roots=knowledge['roots'])
        atomic_json(self.manifests / (commit + ".json"), record)
        if self.koishi:
            combo, _ = self.koishi.prepare(release)
            self._sandbox(release,[str(combo/'bin/node'),str(combo/'gateway/scripts/probe.cjs')], 'koishi-probe', offline=True)
        self._prepared_release = release
        return release

    def _knowledge_archive(self, commit):
        return get_bundle(self.state/'knowledge-release-cache', commit,
            lambda suffix: self._json(API+suffix), asset_name=KNOWLEDGE_ASSET,
            inspector=inspect_dependency_bundle)

    def _prepare_knowledge_payload(self, release: Release):
        spec = knowledge_bundle_spec(self.config)
        if spec is None:
            return None
        if spec == {'mode': 'release'}:
            path, sha = self._knowledge_archive(release.commit)
            spec = {'commit': release.commit, 'sha256': sha}
        else:
            path = self.state/'knowledge-bundles'/(release.commit+'.zip')
        if spec['commit'] != release.commit:
            raise Rejected('knowledge_bundle_commit_mismatch')
        if not path.exists():
            raise Rejected('knowledge_bundle_missing')
        trusted(path)
        manifest = unpack_dependency_bundle(path, Path(release.code_dir).parent/'knowledge-payload',
                                            release.commit, spec['sha256'])
        # The controller runs on CPython 3.12; parse the candidate declaration as data.
        import tomllib
        try:
            declared = tomllib.loads((Path(release.code_dir)/'pyproject.toml').read_text(encoding='utf-8'))
            roots = declared['project']['optional-dependencies']['knowledge']
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise Rejected('knowledge_dependency_contract_mismatch') from exc
        if set(roots) != {k+'=='+v for k,v in manifest['roots'].items()}:
            raise Rejected('knowledge_dependency_contract_mismatch')
        root=Path(release.code_dir).parent
        base=dependency_lock((root/'payload/requirements.lock').read_text(encoding='utf-8'),required=())
        extra=dependency_lock((root/'knowledge-payload/requirements.lock').read_text(encoding='utf-8'))
        if any(base[k]!=extra[k] for k in base.keys() & extra.keys()):
            raise Rejected('knowledge_base_lock_conflict')
        manifest['resolved_spec'] = spec
        return manifest

    def _prepare_note_assets(self, release: Release) -> None:
        """Before stop/switch, verify fixed note art in the launcher's persistent cache."""
        cache = self.base / "data/game-assets"
        for directory in (cache.parent, cache):
            if directory.is_symlink() or directory.resolve() != directory:
                raise Rejected("note_cache_path_not_canonical")
            if not directory.exists():
                directory.mkdir(mode=0o700)
                self.run(["/usr/bin/chown", "ubuntu:ubuntu", str(directory)], timeout=30)
        self.run(["/usr/bin/chown", "ubuntu:ubuntu", str(cache)], timeout=30)
        python = str(Path(release.venv_dir) / "bin/python")
        self._sandbox(release, [python, "-B", "scripts/prepare_note_assets.py",
                      "--cache-dir", str(cache)], "note-assets", offline=False, note_cache=True)

    def _prepare_query_assets(self, release: Release) -> None:
        """Verify public catalog images before stopping the previous instance."""
        cache = self.base / "data/haneoka-asset-cache"
        if cache.parent.is_symlink() or cache.is_symlink() or cache.resolve() != cache:
            raise Rejected("query_cache_path_not_canonical")
        cache.mkdir(mode=0o700, exist_ok=True)
        self.run(["/usr/bin/chown", "ubuntu:ubuntu", str(cache)], timeout=30)
        python = str(Path(release.venv_dir) / "bin/python")
        self._sandbox(release, [python, "-B", "scripts/prepare_query_assets.py",
                      "--cache-dir", str(cache.parent), "--catalog",
                      str(Path(release.code_dir).parent / "test-data/asset-catalog.json")],
                      "query-assets", offline=False, query_cache=True)

    def _quiesce_preparations(self) -> None:
        """An interrupted controller may leave a separately managed test unit."""
        for manifest in self.manifests.glob('*.json'):
            row = json.loads(manifest.read_text())
            if row.get('owner') != 'taki-linux-updater-v1':
                raise Rejected('preparation_manifest_not_owned')
            release = Release(**row['release'])
            root = self.releases / release.commit
            if release.code_dir != str(root / 'code') or release.venv_dir != str(root / 'venv'):
                raise Rejected('preparation_path_not_owned')
            prefix = 'taki-prepare-' + release.commit + '-'
            output = self.run(['/usr/bin/systemctl', 'list-units', '--all', '--type=service',
                               '--plain', '--no-legend', '--full', '--no-pager', prefix + '*.service'], timeout=30)
            names = [line.split()[0] for line in output.splitlines() if line.strip()]
            if any(not re.fullmatch(re.escape(prefix) + r'[a-z0-9-]+\.service', name) for name in names):
                raise Rejected('preparation_unit_not_owned')
            if names:
                self.run(['/usr/bin/systemctl', 'stop', *names], timeout=60)

    def _discard_candidate(self, commit: str) -> None:
        """Explicit retry can rebuild only our unprotected, canonical directory."""
        root = self.releases / commit
        expected = Release(commit, str(root / "code"), str(root / "venv"))
        try:
            row = json.loads((self.manifests / (commit + ".json")).read_text())
            state = json.loads((self.state / "state.json").read_text())
        except (OSError, ValueError) as exc:
            raise Rejected("candidate_already_exists") from exc
        protected = [self.baseline, self.current_release(), Release(**state["current"])]
        if state.get("previous"):
            protected.append(Release(**state["previous"]))
        if expected in protected:
            raise Rejected("candidate_is_protected")
        if (root.is_symlink() or root.resolve() != root or row.get("owner") != "taki-linux-updater-v1"
                or row.get("release") != asdict(expected)):
            raise Rejected("candidate_path_not_owned")
        shutil.rmtree(root)
        (self.manifests / (commit + ".json")).unlink()

    def verify_compatibility(self, previous: Release, candidate: Release) -> None:
        """A successful CI run cannot waive an absent hotfix/data compatibility review."""
        self._manifest(previous)
        self._manifest(candidate)
        self._check_reviewed_fingerprints(previous, candidate)
        if self.koishi:
            self.koishi.combination(previous)
            self.koishi.combination(candidate)
        # Baseline bytes are pinned in configuration and separately reviewed at
        # installation; never rerun its real environment during a rollback gate.
        if candidate != self.baseline:
            self._sandbox(candidate, ["/usr/bin/python3.12", self.config["compatibility_gate"],
                "--repo", candidate.code_dir, "--fixture", self.config["compatibility_fixture"]],
                "compatibility", offline=True)

    def verify_repair(self, failed: Release, candidate: Release) -> None:
        """The fix must still read/write the schema the failed candidate could write."""
        self._manifest(failed)
        self._manifest(candidate)
        self._check_reviewed_fingerprints(failed, candidate, allow_migration=False)

    def _check_reviewed_fingerprints(self, previous: Release, candidate: Release, *, allow_migration=True) -> None:
        try:
            path = Path(self.config["compatibility_policy"])
            trusted(path)
            policy = json.loads(path.read_text())
        except (KeyError, OSError, ValueError) as exc:
            raise Rejected("compatibility_review_required") from exc
        paths = self.config.get("compatibility_paths", [])
        if (policy.get("version") != 2 or not paths or policy.get("critical_paths") != paths
                or len(paths) != len(set(paths))):
            raise Rejected("compatibility_review_required")
        contracts = []
        for release in (previous, candidate):
            observed = fingerprints(Path(release.code_dir), paths)
            matches = [review for review in policy.get("reviews", []) if
                       review.get("fingerprints") == observed
                       and review.get("forward_and_rollback_data_compatible") is True
                       and isinstance(review.get("evidence"), str) and review["evidence"].strip()
                       and review.get("schema_contract")]
            if len(matches) != 1:
                raise Rejected("compatibility_review_required")
            contracts.append(matches[0]["schema_contract"])
        if contracts[0] != contracts[1]:
            migration = policy.get("forward_only_migration", {})
            approved = (allow_migration and getattr(self, 'migration_target', None) == candidate.commit
                and migration.get('previous') == previous.commit
                and migration.get('candidate') == candidate.commit
                and migration.get('from_contract') == contracts[0]
                and migration.get('to_contract') == contracts[1]
                and migration.get('failure_mode') == 'stop_and_repair_forward'
                and isinstance(migration.get('evidence'), str) and bool(migration['evidence'].strip())
                and isinstance(migration.get('authorization'), str) and bool(migration['authorization'].strip()))
            if not approved:
                raise Rejected("persistence_contract_changed")
        for field in ("compatibility_gate", "compatibility_fixture"):
            artifact = Path(self.config.get(field, "/missing"))
            trusted(artifact)
            if hashlib.sha256(artifact.read_bytes()).hexdigest() != self.config.get(field + "_sha256"):
                raise Rejected("compatibility_gate_untrusted")

    def backup(self, previous: Release, candidate: Release) -> str:
        self._switch_proof = None
        old = self._manifest(previous)
        trees, identities = (), ()
        if candidate == self._prepared_release:
            roots = [Path(candidate.code_dir), Path(candidate.venv_dir)]
            if self.koishi:
                roots.append(Path(self.config["koishi_combinations"]) / candidate.commit)
            manifest = self.manifests / (candidate.commit + ".json")
            try:
                trusted(manifest)
                identities = tuple((p, _sealed_identity(p)) for p in [*roots, manifest])
                trees = tuple((p, _sealed_tree(p)) for p in roots)
            except (OSError, Rejected):
                # Legacy or unsealed layouts keep the original complete validation path.
                trees = ()
        new = self._manifest(candidate)
        combination = self.koishi.combination(candidate) if trees and self.koishi else None
        if shutil.disk_usage(self.backups).free < 4 * GIB:
            raise Rejected("insufficient_backup_disk")
        name = str(time.time_ns()) + "-" + previous.commit
        path = self.backups / (name + ".tar")
        # Shared data and credentials stay outside snapshots and are never restored.
        try:
            self.run(["/usr/bin/tar", "--create", "--file=" + str(path), "--exclude=.env",
                      "--exclude=" + previous.code_dir.lstrip("/") + "/data", "--exclude=__pycache__", "--directory=/",
                      previous.code_dir.lstrip("/"), previous.venv_dir.lstrip("/")], timeout=120,
                     budget_root=self.backups, budget_file=path,
                     file_budget_bytes=self.backup_file_budget_bytes)
            self._check_backup_file(path)
            self._preflight_data_backup()
            atomic_json(self.backups / (name + ".json"), {"owner": "taki-linux-updater-v1", "archive": path.name,
                         "previous": old, "candidate": new, "shared_data_restore": False})
        except Exception:
            path.unlink(missing_ok=True)
            raise
        if trees:
            self._switch_proof = _SwitchProof(candidate, str(path), new, combination, trees, identities)
        return str(path)

    def _check_backup_file(self, path: Path) -> None:
        if (path.stat().st_size > self.backup_file_budget_bytes
                or shutil.disk_usage(self.backups).free < 2 * GIB):
            raise Rejected("backup_disk_budget")

    def _preflight_data_backup(self) -> None:
        """Reject a known oversized snapshot before stop, without reading contents.

        Count tar's minimum headers/padding and unique regular-file payloads.
        GNU long-name records and concurrent growth can add more: the actual tar
        still has a bounded writer and final check. No consistent snapshot claim.
        """
        data = self.base / "data"
        if not data.exists() and not data.is_symlink():
            return  # Code-only preparation; stopped snapshot still requires data.
        if data.is_symlink() or data.resolve() != data or not data.is_dir():
            raise Rejected("shared_data_path_changed")
        minimum = minimum_data_archive_bytes(data)
        if minimum > self.backup_file_budget_bytes:
            raise Rejected("data_backup_file_budget")
        if shutil.disk_usage(self.backups).free < minimum + 2 * GIB:
            raise Rejected("insufficient_backup_disk")

    def _service(self) -> dict:
        output = self.run(["/usr/bin/systemctl", "show", "taki.service", "--property=ActiveState,SubState,MainPID,InvocationID,NRestarts"], timeout=15)
        return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)

    def stop(self) -> None:
        if self.koishi: self.koishi.stop()
        self.run(["/usr/bin/systemctl", "stop", "taki.service"], timeout=90)
        state = self._service()
        if state.get("MainPID") != "0" or state.get("ActiveState") not in {"inactive", "failed"}:
            raise Rejected("service_not_stopped")
        self._snapshot_stopped_data()

    def _snapshot_stopped_data(self) -> None:
        """Capture shared data consistently after stop; rollback never restores it."""
        state_file = self.state / "state.json"
        if not state_file.exists():
            return
        transaction = json.loads(state_file.read_text()).get("transaction")
        if not transaction or transaction.get("phase") != "stopping":
            return  # Installer/recovery rollback must not depend on data backup.
        archive = Path(transaction["backup"])
        if archive.parent != self.backups or archive.suffix != ".tar" or archive.is_symlink():
            raise Rejected("backup_path_not_owned")
        manifest = archive.with_suffix(".json")
        row = json.loads(manifest.read_text())
        if row.get("owner") != "taki-linux-updater-v1" or row.get("archive") != archive.name:
            raise Rejected("backup_path_not_owned")
        if row.get("data_archive"):
            return
        data = self.base / "data"
        if data.is_symlink() or data.resolve() != data or not data.is_dir():
            raise Rejected("shared_data_path_changed")
        self._preflight_data_backup()
        snapshot = archive.with_name(archive.stem + "-data.tar")
        try:
            self.run(["/usr/bin/tar", "--create", "--file=" + str(snapshot), "--directory=" + str(self.base),
                      "--exclude=.env", "--anchored", "--exclude=data/haneoka-asset-cache", "data"], timeout=120,
                     budget_root=self.backups, budget_file=snapshot,
                     file_budget_bytes=self.backup_file_budget_bytes)
            self._check_backup_file(snapshot)
            row["data_archive"] = snapshot.name
            row["excluded_rebuildable_paths"] = ["data/haneoka-asset-cache"]
            row["shared_data_restore"] = False
            atomic_json(manifest, row)
        except Exception:
            snapshot.unlink(missing_ok=True)
            raise

    def activate(self, release: Release) -> None:
        proof = self._transaction_switch_proof(release)
        if proof is not None:
            if any(_sealed_tree(path) != digest for path, digest in proof.trees):
                raise Rejected("candidate_changed_since_preverification")
            proof.checked = True
        if self.koishi:
            self.koishi.combination(release)
            if self.koishi.state().get("MainPID") != "0": raise Rejected("gateway_not_stopped")
        self._manifest(release)
        if self._service().get("MainPID") != "0":
            raise Rejected("activation_requires_stopped_service")
        pointer = self.base / ".current-updater"
        if pointer.exists() or pointer.is_symlink():
            pointer.unlink()
        pointer.symlink_to(release.code_dir, target_is_directory=True)
        os.replace(pointer, self.base / "current")
        descriptor = os.open(self.base, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def runtime_directory(self) -> Path:
        """Create volatile controller output before notices or start permits."""
        runtime = Path("/run/taki-updater")
        runtime.mkdir(mode=0o755, exist_ok=True)
        trusted(runtime, directory=True)
        runtime.chmod(0o755)  # UMask=0077 must not hide the non-secret start permit.
        return runtime

    def start(self) -> None:
        policy_guard = self.koishi.prepare_start() if self.koishi else None
        runtime = self.runtime_directory()
        permit = {"release": asdict(self.current_release()),
                  "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}
        if policy_guard is not None:
            permit['policy_guard'] = policy_guard
        atomic_json(runtime / "allowed.json", permit)
        (runtime / "allowed.json").chmod(0o644)
        self.started_at = time.time()
        if self._service().get("ActiveState") == "failed":
            self.run(["/usr/bin/systemctl", "reset-failed", "taki.service"], timeout=30)
        self.run(["/usr/bin/systemctl", "start", "taki.service"], timeout=90)
        if self.koishi: self.koishi.start()

    def healthy(self, release: Release) -> bool:
        if self.koishi: return self.koishi.healthy(release)
        self._manifest(release)
        if self.current_release() != release:
            return False
        first = self._service()
        pid, invocation = first.get("MainPID", "0"), first.get("InvocationID", "")
        if not pid.isdecimal() or pid == "0" or not re.fullmatch(r"[0-9a-f]{32}", invocation):
            return False
        since = self.started_at if self.started_at is not None else time.time()
        deadline, ready_at = self.clock() + self.health_seconds, None
        journal = ["/usr/bin/journalctl", "--namespace=taki", "--no-pager", "--output=json",
                   "_SYSTEMD_UNIT=taki.service", "_SYSTEMD_INVOCATION_ID=" + invocation, "_PID=" + pid]
        while self.clock() < deadline:
            current = self._service()
            if (current != first or current.get("ActiveState") != "active"
                    or current.get("SubState") != "running"):
                return False
            output = self.run(journal + ["--lines=2000", "--since=@" + str(since)], timeout=15)
            ready = False
            for line in output.splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    return False
                if row.get("_SYSTEMD_INVOCATION_ID") != invocation or row.get("_PID") != pid:
                    return False
                message = row.get("MESSAGE", "")
                if not isinstance(message, str) or ERROR.search(message) or str(row.get("PRIORITY")) in {"0", "1", "2", "3"}:
                    return False
            # Ready may predate controller initialization; only errors during the
            # observed window (or the complete new start) should fail stability.
            readiness = self.run(journal + ["--lines=1", "--grep=机器人 .* 已上线"], timeout=15, success_codes=(0, 1))
            for line in readiness.splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    return False
                ready |= (row.get("_SYSTEMD_INVOCATION_ID") == invocation and row.get("_PID") == pid
                          and isinstance(row.get("MESSAGE"), str) and bool(READY.search(row["MESSAGE"])))
            if ready and ready_at is None:
                ready_at = self.clock()
            if ready_at is not None and self.clock() - ready_at >= self.stable_seconds:
                return self._service() == first
            self.sleep(2)
        return False

    def cleanup(self, protected: tuple[Release, ...]) -> None:
        self._quiesce_preparations()
        try:
            from .release_retention import execute
        except ImportError:
            from release_retention import execute
        # Engine calls cleanup while holding update.lock. The planner is also
        # exposed separately without service calls or filesystem writes.
        execute(self.config, protected)
        for generation in self._expired_backups(protected):
            for path in generation:
                path.unlink(missing_ok=True)

    def _expired_backups(self, protected: tuple[Release, ...]) -> list[tuple[Path, ...]]:
        """Plan under update.lock. Failed switches also call cleanup."""
        manifests = sorted(self.backups.glob("*.json"), reverse=True)
        if not protected or len(manifests) <= self.backup_keep_sets:
            return []
        trusted(self.backups, directory=True)
        expired = []
        kept = 0
        for index, manifest in enumerate(manifests):
            # Only the updater's time_ns + source SHA names are eligible. Derive
            # both tar paths rather than trusting references to other sets.
            match = re.fullmatch(r"[0-9]{19}-([0-9a-f]{40})\.json", manifest.name)
            if not match:
                raise Rejected("backup_path_not_owned")
            _check_backup_member(manifest)
            row = json.loads(manifest.read_text())
            code = manifest.with_suffix(".tar")
            data = manifest.with_name(manifest.stem + "-data.tar")
            previous = row["previous"]["release"]
            if (row.get("owner") != "taki-linux-updater-v1" or previous.get("commit") != match[1]
                    or row.get("archive") != code.name or row.get("shared_data_restore") is not False
                    or ("data_archive" in row and row["data_archive"] != data.name)):
                raise Rejected("backup_path_not_owned")
            if index == 0 and ("data_archive" not in row or row["candidate"]["release"] != asdict(protected[0])
                               or (len(protected) > 1 and previous != asdict(protected[1]))):
                # A failed or superseded candidate must not displace a usable pair.
                return []
            members = (code, data) if "data_archive" in row else (code,)
            keep = "data_archive" in row and kept < self.backup_keep_sets
            for path in members:
                if keep or path.exists() or path.is_symlink():
                    _check_backup_member(path)
            if keep:
                _check_archive_roots(code, {previous[k].lstrip("/") for k in ("code_dir", "venv_dir")})
                _check_archive_roots(data, {"data"})
                kept += 1
            else:
                # The manifest is removed last, so an interrupted prune can resume.
                expired.append((*members, manifest))
        return expired


def recover_engine(engine: Engine) -> RunResult:
    """After abandoning preparation, restart a boot-gated known-good unit."""
    result = engine.run(recover_only=True)
    if result.status not in {"recovered", "no_transaction"}:
        return result
    try:
        with engine.lock_factory(engine.state_dir / "update.lock"):
            state = engine.load_state()
            if not state or state.get("paused") or state.get("transaction"):
                return RunResult("paused", reason="recovery_state_changed")
            release = Release(**state["current"])
            backend = engine.backend
            if backend.current_release() != release:
                return engine._pause(state, "release_drift_during_recovery")
            service = backend._service()
            if service.get("MainPID") == "0" and service.get("ActiveState") in {"inactive", "failed"}:
                try:
                    backend.start()
                    if not backend.healthy(release):
                        raise Rejected("recovered_release_unhealthy")
                except Exception as exc:
                    reason = exc.code if isinstance(exc, Rejected) else "recovery_start_failed"
                    return engine._pause(state, reason)
                return RunResult("recovered", release.commit, "known_good_restarted")
            return result
    except LockBusy:
        return RunResult("busy", reason="another_controller_holds_lock")


def validate_config(config: dict) -> None:
    """The installed controller is scoped to the already-reviewed Taki instance."""
    base, control = "/home/ubuntu/taki", "/usr/local/lib/taki-updater"
    knowledge_bundle_spec(config)
    backup_file_budget(config)
    backup_keep_sets(config)
    pins = config.get('retention_pins', [])
    if not isinstance(pins, list) or any(not isinstance(p, str) or not SHA_RE.fullmatch(p) for p in pins):
        raise Rejected('retention_pins_invalid')
    if type(config.get('koishi_auto_stage', False)) is not bool:
        raise Rejected('koishi_auto_stage_configuration_invalid')
    if config.get('runtime_mode','bot') not in ('bot','koishi'): raise Rejected('runtime_mode_invalid')
    if config.get('runtime_mode')=='koishi' and (config.get('koishi_combinations')!='/opt/taki-combinations'
            or config.get('koishi_health_token_file')!='/etc/taki-backend-token' or config.get('koishi_health_port')!=8766):
        raise Rejected('koishi_configuration_out_of_scope')
    baseline = {"commit": "5ea0f085c9863b98c0384e086460cedd98a5f662",
                "code_dir": base + "/releases/5ea0f085c9863b98c0384e086460cedd98a5f662-snapshot",
                "venv_dir": base + "/venv"}
    required = {"base": base, "state_dir": "/var/lib/taki-updater", "baseline": baseline,
                "compatibility_policy": control + "/compatibility-policy.json",
                "compatibility_gate": control + "/validate_no_fever.py",
                "compatibility_fixture": control + "/song_meta_no_fever.json",
                "credential_paths": [base + "/config", base + "/data", base + "/logs"]}
    if any(config.get(k) != v for k, v in required.items()):
        raise Rejected("controller_configuration_out_of_scope")
    for key in ("baseline_digest", "launcher_sha256", "compatibility_gate_sha256", "compatibility_fixture_sha256"):
        if not isinstance(config.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", config[key]):
            raise Rejected("controller_configuration_invalid")
    if not isinstance(config.get("compatibility_paths"), list) or not config["compatibility_paths"]:
        raise Rejected("controller_configuration_invalid")
    if (config.get("health_seconds") != 120 or config.get("stable_seconds") != 20):
        raise Rejected("controller_configuration_invalid")


def status_document(engine: Engine) -> dict:
    """Read recorded state/progress only; never resolve main or run the updater."""
    state = engine.load_state()
    if state is None:
        return {"status": "uninitialized"}
    transaction = state.get("transaction")
    target = transaction["commit"] if transaction else next(
        (event["commit"] for event in reversed(state["events"])
         if event.get("status") in {"deferred", "rejected", "updated"}
         and isinstance(event.get("commit"), str) and SHA_RE.fullmatch(event["commit"])),
        state["current"]["commit"])
    result = dict(state, observed_target=target)
    path = engine.state_dir / "bundle-cache" / (target + ".download.json")
    if path.exists() or path.is_symlink():
        trusted(path)
        if path.stat().st_size > 4096:
            raise Rejected("download_progress_invalid")
        row = json.loads(path.read_text())
        if (not isinstance(row, dict) or row.get("version") != 1 or row.get("commit") != target
                or row.get("stage") not in {"downloading", "verifying_digest", "digest_verified",
                                             "verified", "waiting_for_retry", "rejected"}
                or row.get("route") not in {"release", "asset_api", "cache"}
                or type(row.get("received_bytes")) is not int or not 0 <= row["received_bytes"] <= 128 * 1024 * 1024
                or (row.get("expected_bytes") is not None and
                    (type(row["expected_bytes"]) is not int or not 0 < row["expected_bytes"] <= 128 * 1024 * 1024))
                or not isinstance(row.get("at"), str) or len(row["at"]) > 40):
            raise Rejected("download_progress_invalid")
        result["download"] = {key: row[key] for key in
                              ("stage", "route", "received_bytes", "expected_bytes", "at")}
    return result


def human_status(state: dict) -> str:
    """Explain recorded updater state without claiming live process/QQ health."""
    if state.get("status") == "uninitialized":
        return "更新控制器尚未初始化。"
    target = state["observed_target"]
    lines = ["控制器记录的运行版本：" + state["current"]["commit"], "观察目标版本：" + target]
    transaction = state.get("transaction")
    retry = state.get("download_retries", {}).get(target)
    if state.get("paused"):
        lines.append("更新状态：已暂停（" + state["paused"] + "）")
    elif target in state["failed"]:
        lines.append("更新状态：该版本被阻止（" + state["failed"][target]["reason"] + "）")
    elif transaction:
        phases = {"preparing": "准备候选版本", "verifying": "检查兼容性", "backing_up": "备份",
                  "stopping": "停止旧进程", "activating": "切换版本", "starting": "启动新版",
                  "checking_health": "验收新版"}
        phase = "下载候选安装包" if (transaction["phase"] == "preparing" and
                                      transaction.get("preparation_step") == "downloading") else phases.get(transaction["phase"], "正在回退")
        lines.append("更新状态：" + phase)
    elif retry and target != state["current"]["commit"]:
        lines.append("更新状态：等待下次重试，旧版未切换")
    else:
        lines.append("更新状态：无活动事务，等待定时检查")
    download = state.get("download")
    if download:
        total = download["expected_bytes"]
        amount = f'{download["received_bytes"] / 1048576:.2f} MB'
        if total is not None:
            amount += f" / {total / 1048576:.2f} MB"
        stages = {"downloading": "下载中", "verifying_digest": "校验摘要中", "digest_verified": "摘要通过",
                  "verified": "安装包验证通过", "waiting_for_retry": "下载等待重试", "rejected": "下载被拒绝"}
        routes = {"release": "Release 主线路", "asset_api": "官方资产 API", "cache": "已验证缓存"}
        lines.append("目标包：" + stages[download["stage"]] + "；" + amount + "；" + routes[download["route"]])
        lines.append("下载记录时间（UTC）：" + download["at"])
    if retry and target != state["current"]["commit"]:
        next_at = datetime.fromtimestamp(retry["after"], timezone.utc).isoformat(timespec="seconds")
        lines.append("最早再次尝试（UTC）：" + next_at + "；实际由定时器触发")
    lines.append("此处为控制器记录；实际进程版本和 QQ 功能另行核验。")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Taki reviewed public-main Linux updater")
    parser.add_argument("--config", default="/etc/taki-updater.json")
    parser.add_argument("command", choices=("check", "recover", "status", "cleanup-plan", "resume", "rollback", "migrate", "watch-ready"))
    parser.add_argument("--retry-commit")
    parser.add_argument("--target-commit")
    parser.add_argument("--human", action="store_true", help="Chinese read-only status (status only)")
    args = parser.parse_args(argv)
    try:
        if args.command not in ("migrate",) and args.target_commit is not None:
            raise Rejected("migration_target_unexpected")
        if args.human and args.command != "status":
            raise Rejected("human_status_only")
        if os.name != "posix" or os.geteuid() != 0:
            raise Rejected("controller_requires_root")
        path = Path(args.config)
        trusted(path)
        config = json.loads(path.read_text())
        validate_config(config)
        trusted(Path(config["state_dir"]), directory=True)
        if args.command in ("check", "migrate", "watch-ready"):
            marker = Path("/usr/local/lib/taki-updater/installation.json")
            trusted(marker)
            if json.loads(marker.read_text()).get("phase") != "installed":
                print(json.dumps({"status": "deferred", "reason": "installation_incomplete"}))
                return 1 if args.command == 'migrate' else 0
        if args.command == 'cleanup-plan':
            try:
                from .release_retention import plan
            except ImportError:
                from release_retention import plan
            result = plan(config)
        elif args.command == "status":
            # Loading state does not need a backend; its constructor creates
            # preparation folders, which a read-only status must not do.
            result = status_document(Engine(config["state_dir"], backend=None))
            if args.human:
                print(human_status(result))
                return 0
        else:
            target = args.target_commit if args.command == 'migrate' else None
            if args.command == 'migrate' and (target is None or not SHA_RE.fullmatch(target)):
                raise Rejected('migration_target_required')
            backend = LinuxBackend(config)
            backend.migration_target = target
            engine = Engine(config["state_dir"], backend, migration_target=target)
            if args.command != "watch-ready" and engine.backend.koishi:
                engine.backend.koishi.publish_notice(None)
            if args.command == "watch-ready":
                result = asdict(engine.backend.watch_ready(engine))
            elif args.command == "resume":
                result = asdict(engine.resume(retry_commit=args.retry_commit))
            elif args.command == "rollback":
                result = asdict(engine.rollback())
            elif args.command == "recover":
                result = asdict(recover_engine(engine))
            else:
                result = asdict(engine.run())
        if args.command not in ("status", "cleanup-plan", "watch-ready") and engine.backend.koishi:
            engine.backend.koishi.publish_notice(engine.load_state())
        print(json.dumps(result, ensure_ascii=True, sort_keys=True))
        if args.command == "migrate":
            return 0 if result.get("status") in {"updated", "up_to_date"} else 1
        if args.command == "rollback":
            return 0 if result.get("status") == "rolled_back" and result.get("reason") == "operator_requested" else 1
        return 1 if result.get("status") in {"error", "state_error", "paused"} else 0
    except Exception as exc:
        print(json.dumps({"status": "error", "reason": exc.code if isinstance(exc, (Deferred, Rejected)) else type(exc).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
