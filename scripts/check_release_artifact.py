# L3
# Input: 含 wheel／sdist 的发布目录，或 check(path) 接收的单个归档路径。
# Output: CLI 输出通过提示或失败；check(path) 成功返回 None，失败抛异常；检查 commands.py、别名及 sdist 必需文档的存在性，并排查禁止条目；仅允许指定彩蛋静态图片。
# Pos: L2.md 的发布包内容检查入口，由 CI 和人工发布验证调用。
# Effects/Dependencies: 使用标准库只读归档并输出结果；通过检查不证明业务运行正常。

"""Check that release archives carry aliases but no local runtime data."""

from __future__ import annotations

import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath


PRIVATE_NAMES = {
    ".env", "ournotes-cache.json", "ai-quota.json", "ai-metrics.json",
    "update-notices.sqlite3",
}
BUNDLED_MEDIA = {
    ("ournotes_bot", "platforms", "qq", "assets", "card-947.png"),
    ("ournotes_bot", "platforms", "qq", "assets", "no-car.png"),
}
BUNDLED_JSON = {
    ("ournotes_bot", "sources", "haneoka", "visual_skill_contracts.json"),
    ("ournotes_bot", "sources", "haneoka", "game_assets.json"),
}
# Source-only public build inputs: required by build_downstream_console.py.
# Match the entire path below the single sdist root, never a filename/suffix.
SDIST_BUILD_JSON = {
    ("deploy", "licenses", "koishi-console", "downstream-inputs.json"),
    ("deploy", "licenses", "koishi-console", "downstream-inputs-public-v2.json"),
    ("deploy", "licenses", "koishi-console", "candidate3-source-index.json"),
    ("deploy", "licenses", "koishi-console", "candidate4-source-index.json"),
    ("deploy", "licenses", "koishi-console", "downstream-inputs-candidate4.json"),
    ("deploy", "licenses", "koishi-console", "rollup-linux-x64-glibc-coverage.json"),
    ("deploy", "licenses", "koishi-console", "gateway-notices.json"),
    ("koishi", "vendor", "console-candidate.json"),
    ("koishi", "package.json"),
    ("koishi", "package-lock.json"),
    ("koishi", "compat", "cache-content-type", "package.json"),
    ("koishi", "compat", "cache-content-type", "upstream-materials.json"),
}
SDIST_REQUIRED = SDIST_BUILD_JSON | {
    ("koishi", "vendor", "taki-console-0.1.0-candidate.4.tgz"),
    ("koishi", "vendor", "README.md"),
    ("koishi", "recovery.cjs"),
    ("deploy", "product_identity.py"),
    ("deploy", "recovery_authority.py"),
    ("koishi", "compat", "cache-content-type", "LICENSE"),
    ("koishi", "compat", "cache-content-type", "README.md"),
    ("koishi", "compat", "cache-content-type", "index.cjs"),
}
MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mp3"}


def check(path: Path) -> None:
    if path.name.endswith(".whl"):
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    elif path.name.endswith(".tar.gz"):
        with tarfile.open(path, "r:gz") as archive:
            names = [member.name for member in archive.getmembers() if member.isfile()]
    else:
        raise ValueError("unsupported release archive")

    aliases = False
    code = False
    documents: set[str] = set()
    source_paths: set[tuple[str, ...]] = set()
    expected_media = {("src", *asset) for asset in BUNDLED_MEDIA} if path.name.endswith(".tar.gz") else BUNDLED_MEDIA
    media: set[tuple[str, ...]] = set()
    project_license = False
    for name in names:
        parts = PurePosixPath(name).parts
        if path.name.endswith(".tar.gz") and len(parts) > 1:
            source_paths.add(parts[1:])
            project_license |= parts[1:] == ("LICENSE",)
        elif path.name.endswith(".whl") and parts[0].endswith(".dist-info"):
            project_license |= parts[1:] in {("licenses", "LICENSE"), ("LICENSE",)}
        leaf = parts[-1]
        aliases |= leaf == "query_aliases.json"
        code |= len(parts) >= 2 and parts[-2:] == ("ournotes_bot", "commands.py")
        documents.add(leaf)
        runtime_dir = ("asset-cache" in parts or "runtime" in parts
                       or ("data" in parts and not path.name.endswith(".whl")))
        private_env = leaf.startswith(".env.") and leaf != ".env.example"
        source_build_json = path.name.endswith(".tar.gz") and parts[1:] in SDIST_BUILD_JSON
        if PurePosixPath(leaf).suffix.lower() in MEDIA_SUFFIXES:
            asset = parts[1:] if path.name.endswith(".tar.gz") else parts
            if asset not in expected_media:
                raise ValueError(f"unexpected media in {path.name}: {name}")
            media.add(asset)
        if (leaf in PRIVATE_NAMES or private_env or (leaf.endswith(".json") and leaf != "query_aliases.json" and parts[-4:] not in BUNDLED_JSON and not source_build_json)
                or leaf.endswith((".log", ".pyc", ".sqlite", ".db", ".sqlite3", ".sqlite3-journal", ".sqlite3-wal", ".sqlite3-shm"))
                or runtime_dir):
            raise ValueError(f"runtime or private file in {path.name}: {name}")
    if not project_license:
        raise ValueError(f"missing project LICENSE in {path.name}")
    if missing_media := expected_media - media:
        raise ValueError(f"missing bundled images in {path.name}: {sorted(missing_media)}")
    engine_driver = ("ournotes_bot", "sources", "haneoka", "activity_infographic_engine.cjs")
    if not any(PurePosixPath(name).parts[-len(engine_driver):] == engine_driver for name in names):
        raise ValueError(f"missing activity infographic engine driver in {path.name}")
    if not aliases or not code:
        raise ValueError(f"missing query aliases or bot code in {path.name}")
    required = {'CHAT_AGENT_C2.md', 'STORY_ENGINE.md', 'CHAT_MEMORY_C3.md', 'CHAT_IMAGES_V1.md', 'CHAT_QQ_QUOTE_EVIDENCE.md', 'CHAT_PROACTIVE_G1.md', 'CHAT_SERVICE_JOBS.md', 'CHAT_AGENT_F1.md',
                'chat_capabilities.py', 'story_service.py', 'story_cli.py', 'story.py', 'story_files.py', 'story_retrieval.py', 'chat_memory.py', 'chat_images.py', 'chat_jobs.py', 'proactive_chat.py', 'chat_proactive_runtime.py', 'chat_followup.py',
                "chat.py", "chat_agent.py", "chat_context.py", "chat_store.py",
                "continuation.py", "field_query.py", "card_query.py", "cutoff_history.py", "cutoff_sampler.py", "cutoff_trends.py",
                "knowledge.py", "knowledge_files.py", "knowledge_embeddings.py", "knowledge_retrieval.py",
                "knowledge_service.py", "knowledge_cli.py", "QUERY_CHAT_PACKAGE2B.md", "knowledge-draft.md",
                "model_calls.py", "model_provider.py", "native_tools.py", "model_runtime.py", "model_config.py", "usage_ledger.py", "QUERY_CHAT_PACKAGE3.md",
                "runtime_tasks.py", "notice_gateway.py", "notice_reports.py", "data_owner.py", "backend.py", "backend_protocol.py", "backend_bootstrap.py", "delivery_ledger.py", "replies.py", "KOISHI_BACKEND_V1.md",
                "CUTOFF_HISTORY.md", "QUERY_UPGRADE_V1.md", "query-upgrade-v1.env.example",
                "moenotes_open.py", "META_OPEN.md", "THIRD_PARTY.md",
                "transport.py", "identity.py", "chart_paths.py", "errors.py", "json_validation.py",
                "NotoSansSC.ttf", "Roboto.ttf", "NotoSansSC-OFL.txt", "Roboto-OFL.txt", "night-art.txt",
                "game_assets.json", "visual_skill_contracts.json"}
    for area in ('domain','sources'):
        if not any(PurePosixPath(name).parts[-3:]==('ournotes_bot',area,'chat_images.py') for name in names):
            raise ValueError(f'missing {area}/chat_images.py in {path.name}')
    retired = {"efficiency_query.py", "haneoka_meta_query.py", "meta_parameters.py", "meta_model.py",
               "song_meta.py", "site_meta.py", "moenotes_music_data.py", "verify_meta_reference.py"}
    if retired & documents:
        raise ValueError(f"retired score-table modules in {path.name}: {sorted(retired & documents)}")
    development_gate = {"check_architecture.py", "test_architecture.py", "architecture_exceptions.json"}
    if development_gate & documents:
        raise ValueError(f"development architecture gate in {path.name}")
    missing = required - documents
    if missing:
        raise ValueError(f"missing release files in {path.name}: {sorted(missing)}")
    if not any(PurePosixPath(name).parts[-3:] == ("ournotes_bot", "application", "recovery_entry.py") for name in names):
        raise ValueError(f"missing recovery backend entry in {path.name}")
    if not any(PurePosixPath(name).parts[-3:] == ("ournotes_bot", "domain", "card_query.py") for name in names):
        raise ValueError(f"missing canonical card query domain in {path.name}")
    if not {"event_cutoffs.py", "HANEOKA_CUTOFFS.md"} <= documents:
        raise ValueError(f"missing Haneoka cutoff preview resources in {path.name}")
    if path.name.endswith(".tar.gz"):
        if any(path[:2] == ("koishi", "vendor") and path not in SDIST_REQUIRED for path in source_paths):
            raise ValueError(f"unexpected Console vendor member in {path.name}")
        missing_build_inputs = SDIST_REQUIRED - source_paths
        if missing_build_inputs:
            raise ValueError(f"missing source build inputs in {path.name}: {sorted(missing_build_inputs)}")
        needed = {"README.md", "THIRD_PARTY.md", "LOCAL_QQ_TEST.md", "昵称词表维护规范.md", ".env.example",
                  "更新日志.md"}
        if not needed.issubset(documents):
            raise ValueError(f"missing source documentation in {path.name}")


def main() -> None:
    folder = Path(sys.argv[1]) if len(sys.argv) == 2 else Path("dist")
    archives = sorted(list(folder.glob("*.whl")) + list(folder.glob("*.tar.gz")))
    if not any(path.name.endswith(".whl") for path in archives) or not any(
        path.name.endswith(".tar.gz") for path in archives
    ):
        raise SystemExit("expected both wheel and source archive")
    for path in archives:
        check(path)
        print(f"Checked {path.name}")


if __name__ == "__main__":
    main()
