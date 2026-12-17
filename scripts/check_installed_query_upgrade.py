# L3
# Input: An isolated Python installation containing the built distribution.
# Output: Installed module/resource/history smoke-check result; no game-data fetch.
# Pos: Scripts / release validation; see L2.md.
# Effects: Temporary SQLite fixture only, no external network or production configuration.
"""Run with python -I from outside the checkout after wheel or sdist installation."""
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile


def main():
    import asyncio
    # Windows creates a local self-pipe for the event loop. Establish it before
    # forbidding network; all installed application work still runs under the hook.
    loop = asyncio.new_event_loop()
    os.environ.update(QQ_APP_ID="", QQ_APP_SECRET="", AI_API_KEY="", MOENOTES_OPEN_SECRET="", BDON_OPENPLATFORM="",
                      OURNOTES_QUERY_AI_API_KEY="", OURNOTES_AI_PROFILE_FILE="")
    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise AssertionError("installed smoke check must stay offline")
    sys.addaudithook(offline)
    root = Path(__file__).resolve().parents[1]
    modules = ('application.chat_capabilities', 'application.story_service', 'application.story_cli', 'domain.story', 'sources.story_files', 'query.story_retrieval', 'domain.chat_memory', 'domain.chat_images', 'sources.chat_images', 'application.chat_jobs', 'application.proactive_chat', 'application.chat_proactive_runtime',
               "domain.chat", "application.chat_agent", "application.chat_context", "application.chat_store",
               "application.runtime_tasks", "application.notice_gateway", "application.notice_reports", "application.data_owner", "application.backend_bootstrap", "application.backend", "application.backend_protocol", "application.delivery_ledger", "application.replies", "application.reply_preparation", "query.continuation", "query.field_query", "sources.cutoff_history",
               "sources.cutoff_sampler", "rendering.cutoff_trends", "platforms.qq.qq",
               "domain.meta_query", "domain.card_query", "sources.haneoka.song_metrics", "query.song_metrics", "rendering.song_metrics_layout",
               "sources.haneoka.chart_rates", "query.song_analysis_intent", "query.song_analysis",
               "domain.knowledge", "sources.knowledge_files", "sources.knowledge_embeddings",
               "domain.model_calls", "sources.model_provider", "natural_query.native_tools",
               "application.model_runtime", "application.model_config", "application.model_admin", "application.usage_ledger",
               "query.knowledge_retrieval", "application.knowledge_service", "application.knowledge_cli",
               "sources.moenotes_open",
               "sources.haneoka.chart_data", "sources.haneoka.catalog", "sources.haneoka.catalog_records",
               "sources.haneoka.catalog_text", "sources.haneoka.catalog_assets", "sources.haneoka.event_cutoffs",
               "sources.haneoka.event_metadata",
               "query.activity_query", "query.character_query", "query.gacha_query", "query.info_query",
               "query.contracts.info", "domain.info_catalog", "sources.haneoka.info_catalog",
               "rendering.info_layout", "sources.errors", "sources.json_validation",
               "rendering.night_assets", "rendering.card_board", "rendering.card_rows",
               "rendering.event_gacha_layout", "rendering.activity_sheet", "rendering.gacha_sheet",
               "rendering.song_art", "rendering.song_layout", "rendering.chart_layout", "rendering.character_layout",
               "domain.query_dates", "query.release_query", "sources.haneoka.catalog_dates", "query.info_filters",
               "domain.activity_guide", "domain.trial_route", "rendering.guide_canvas", "rendering.guide_rewards",
               "application.watch_reply", "query.player_watch", "query.watch_arena", "sources.player_observations",
               "domain.ranking_changes", "query.ranking_periods", "query.ranking_positions", "query.arena_overview",
               "rendering.player_watch", "rendering.watch_pillow", "rendering.arena_panels", "rendering.arena_panels_pillow",
               "rendering.arena_rank_html", "rendering.ranking_pillow", "rendering.cutoff_html", "rendering.ranking_layout",
               "rendering.arena_layout", "rendering.arena_stage", "rendering.night_board", "rendering.night_plot",
               "sources.haneoka.card_readings", "sources.haneoka.arena_profiles", "sources.haneoka.song_release",
               "sources.haneoka.transport", "sources.haneoka.identity", "sources.haneoka.chart_paths")
    for name in modules:
        module = importlib.import_module("ournotes_bot." + name)
        assert not Path(module.__file__).resolve().is_relative_to(root), "imported source checkout"
    from ournotes_bot.domain.card_query import CardRequest, CardFilters
    from ournotes_bot.query.card_catalog import CardRequest as LegacyRequest, CardFilters as LegacyFilters
    assert CardRequest is LegacyRequest and CardFilters is LegacyFilters, "card query types diverged"
    from ournotes_bot.platforms.qq.qq import _prepare_reply
    import hashlib
    reply = _prepare_reply("/查卡 947", None, None)
    assert hashlib.sha256(reply.image).hexdigest() == "4f0d407c54f31f9ed3c590b221ab7aabd91ea9aee6f739cb8416c7603be8b9bd"
    assert reply.context is None
    sticker = _prepare_reply("ycm", None, None)
    assert hashlib.sha256(sticker.image).hexdigest() == "7fe4279e35e38e16a149d1a222a1d54bb325653f0f0bad05832152f9cf0e744e"
    assert sticker.original_size and sticker.context is None
    distribution = importlib.metadata.distribution("taki-ournotes-bot")
    from ournotes_bot.query.entity_lexicon import _default_alias_file
    alias_file = _default_alias_file().resolve()
    assert alias_file.is_file(), "missing installed resource: query_aliases.json"
    assert not alias_file.is_relative_to(root)
    # pip --target relocates data-files without rewriting their RECORD paths.
    # Verify actual installed resources through the runtime's resource locator.
    assert (alias_file.parent / "THIRD_PARTY.md").is_file(), "missing installed attribution: THIRD_PARTY.md"
    from ournotes_bot.sources.cutoff_history import CutoffHistory, OpenCutoffHistory
    from ournotes_bot.sources.moenotes_open import OpenClient, CONTRACT, TIME_KIND
    from ournotes_bot.sources.moenotes_events import EventSnapshot, EventSong, BoardSnapshot
    from ournotes_bot.query.continuation import parse_operation, ContextStore
    from ournotes_bot.sources.errors import ChartDataError
    from ournotes_bot.sources.chart_data import ChartDataError as ExistingChartDataError
    from ournotes_bot.sources.haneoka.identity import release_identity
    assert ChartDataError is ExistingChartDataError
    assert release_identity({"schema": "haneoka-resource-release-identity-v1", "server": "intl",
                             "releaseId": "r-0123456789abcdef0123", "sourceId": "installed-smoke"}, "intl")["server"] == "intl"
    assert parse_operation("/问 第三个").value == 3
    assert ContextStore().capacity == 1024
    with tempfile.TemporaryDirectory() as folder:
        from types import SimpleNamespace
        from unittest.mock import patch
        from ournotes_bot.config import Settings
        from ournotes_bot.application.backend_bootstrap import build_backend
        from ournotes_bot.application.usage_ledger import UsageLedger
        settings = Settings('', '', 'https://fixture.invalid', Path(folder)/'data/cache.json', 6,
                            update_notices=False, knowledge_dir=Path(folder)/'knowledge')
        args = SimpleNamespace(port=8765, instance_id='installed', app_id='fixture', state_dir=str(Path(folder)/'state'))
        with patch.dict(os.environ, {'OURNOTES_BACKEND_TOKEN':'fixture-'*8,'OURNOTES_RUNTIME_DATA_DIR':str(Path(folder)/'data')}), \
             patch('ournotes_bot.application.backend_bootstrap.create_app',side_effect=lambda backend,*_:backend):
            backend = build_backend(args, settings)
        try:
            assert backend.model_runtime.config.status()['code'] == 'model_not_configured'
            assert backend.model_runtime.usage.summary()['attempts'] == 0
        finally:
            loop.run_until_complete(backend.close())
            loop.close()
        reopened = UsageLedger(Path(folder)/'state/usage-v1.sqlite3','installed\0fixture')
        reopened.close()
        from ournotes_bot.application.knowledge_service import KnowledgeService
        from ournotes_bot.sources.knowledge_embeddings import LocalBgeEncoder
        from ournotes_bot.domain.knowledge import KnowledgeScope
        knowledge = KnowledgeService(Path(folder)/'knowledge', Path(folder)/'knowledge.sqlite3', LocalBgeEncoder(None))
        try:
            assert knowledge.refresh()['code'] == 'empty'
            assert knowledge.retrieve('已审核资料', KnowledgeScope(), knowledge.approved_set_revision).code == 'empty'
        finally:
            knowledge.close()
        store = CutoffHistory(Path(folder) / "history.sqlite3", min_free_mb=0)
        song = EventSong("1", "100001", "合成安装测试", collect_status="collecting")
        event = EventSnapshot("jp", "1", "合成安装测试", "nowOn", None, None, (song,))
        stamp = 1790937673000
        board = BoardSnapshot(song, (2**100, 0), stamp, stamp, stamp)
        assert store.record(event, board) == "valid"
        assert store.read(event, song, (1, 2)).points[0].scores == (2**100, 0)
        from dataclasses import replace
        formal = OpenCutoffHistory(Path(folder) / "formal.sqlite3", min_free_mb=0)
        captured = replace(board, source="open", time_kind=TIME_KIND, contract_version=CONTRACT)
        assert formal.record(event, captured) == "valid"
        assert formal.read(event, song, (1, 2)).points[0].source == "open"
        from ournotes_bot.sources.cutoff_history import HaneokaCutoffHistory
        from ournotes_bot.sources.haneoka.event_cutoffs import CONTRACT as HC, TIME_KIND as HT
        haneoka = HaneokaCutoffHistory(Path(folder) / "haneoka.sqlite3", min_free_mb=0)
        assert haneoka.record(event, replace(board, scores=(100, 0), source="haneoka", time_kind=HT, contract_version=HC)) == "valid"
        assert haneoka.read(event, song, (1, 2)).points[0].source == "haneoka"
        assert "configured=False" in repr(OpenClient())
    from ournotes_bot.rendering.haneoka_theme import font
    from ournotes_bot.sources.haneoka.game_assets import MANIFEST
    from ournotes_bot.sources.haneoka.visual_skill_contracts import contracts
    from ournotes_bot.data import Song, SongRepository
    assert font(24).getlength('完整图片')>0 and font(24,numeric=True).getlength('100')>0
    assert 'skin001.png' in MANIFEST and contracts()
    from ournotes_bot.rendering.night_assets import ASSETS
    assert {"member-list/media/frame-SSR.png", "support-list/media/frame-SSR.png"} <= ASSETS.keys()
    assert all(len(bytes.fromhex(digest)) == 32 for digest in ASSETS.values())
    with tempfile.TemporaryDirectory() as folder:
        repository = SongRepository("", Path(folder) / "cache.json")
        repository.songs = [
            Song(100001, '安装测试', ('安装测试',), 'MyGO!!!!!', '', '', '', '', '', ()),
            Song(100002, '离线验证', ('离线验证',), 'MyGO!!!!!', '', '', '', '', '', ()),
        ]
        reply = _prepare_reply("/查曲 MyGO", repository, None)
        assert reply.business_status == "success" and reply.image
        assert "ID 100001 安装测试" in reply.text and "ID 100002 离线验证" in reply.text
        short = _prepare_reply("/查曲 id1", repository, None)
        assert short.business_status == "invalid_arguments" and "完整歌曲 ID" in short.text and not short.image
    from ournotes_bot.query.contracts.info import InfoAnswer, InfoView, InfoRow, info_text
    from ournotes_bot.rendering.info_layout import render_info
    views = (InfoView('资料安装测试', rows=(InfoRow('完整结果', ('离线正文',), command='/查角色 1'),)),)
    pages = render_info(InfoAnswer(info_text(views), views=views), load=lambda *a: None)
    assert len(pages) == 1 and pages[0].image and '/查角色 1' in pages[0].text
    print(json.dumps({"installed_version": distribution.version, "modules": len(modules),
                      "isolated": True, "network": False, "resources": True, "history": True,
                      "native_backend_ownership": True}))


if __name__ == "__main__":
    main()
