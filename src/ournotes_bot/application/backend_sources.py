# L3: Shared release/runtime digest inventory. Order is part of the compatibility contract.
TRANSPORT_PROTOCOL = {'major': 2, 'minor': 2}
CODE_FILES = ('backend.py', 'backend_protocol.py', 'delivery_ledger.py', 'replies.py',
              'backend_bootstrap.py', 'runtime_tasks.py', 'notice_gateway.py', 'notice_reports.py',
              'data_owner.py', 'backend_sources.py', 'admin.py', 'diagnostics.py', 'operations.py', 'operations_sources.py', 'operations_runtime.py',
              '../ai_query.py', '../natural_query/query_metrics.py', '../natural_query/query_agent.py',
              '../domain/query_policy.py', '../query/continuation.py', 'model_execution.py', 'conversation_state.py',
              'knowledge_service.py', 'knowledge_cli.py', '../domain/knowledge.py',
              '../sources/knowledge_files.py', '../sources/knowledge_embeddings.py', '../query/knowledge_retrieval.py')
CODE_FILES += ('model_runtime.py', 'persona.py', 'model_config.py', 'model_admin.py', 'usage_ledger.py', '../domain/model_calls.py',
               '../sources/model_provider.py', '../natural_query/native_tools.py', 'site_lookup.py', '../sources/haneoka/notices.py')
CODE_FILES += ('chat_agent.py','chat_context.py','chat_store.py','../domain/chat.py')
CODE_FILES += ('chat_capabilities.py',)
CODE_FILES += ('story_service.py','story_cli.py','../domain/story.py','../sources/story_files.py','../query/story_retrieval.py')
CODE_FILES += ('../domain/chat_memory.py',)
CODE_FILES += ('../domain/chat_images.py','../sources/chat_images.py')
CODE_FILES += ('chat_jobs.py','proactive_chat.py')
CODE_FILES += ('chat_proactive_runtime.py',)
CODE_FILES += ('chat_followup.py',)
CODE_FILES += ('chat_tasks.py','chat_recovery.py')
CODE_FILES += ('../natural_query/query_validation.py',)

CODE_FILES += ('../query/entity_lexicon.py', 'chat_topics.py', 'site_guide.py')

# Shared runtime digest for the explicit development query composition only.
# This is not task09's product selection or recursive artifact inventory.
QUERY_CODE_FILES = (
    'backend.py', 'backend_protocol.py', 'delivery_ledger.py', 'replies.py',
    'backend_bootstrap.py', 'runtime_tasks.py', 'data_owner.py', 'backend_sources.py',
    'admin.py', 'diagnostics.py', 'operations.py', 'operations_sources.py', 'operations_runtime.py',
    '../natural_query/parser.py', '../natural_query/query_agent.py', '../natural_query/query_metrics.py',
    '../natural_query/query_validation.py', '../domain/query_policy.py', '../domain/query_context.py',
    '../domain/knowledge.py', '../domain/model_calls.py', '../query/continuation.py',
    '../query/entity_lexicon.py', 'model_execution.py', 'conversation_state.py', 'query_runtime.py',
)
IMAGE_FILES = ('../domain/query_images.py', '../rendering/image_output.py')
CODE_FILES += IMAGE_FILES
QUERY_CODE_FILES += IMAGE_FILES
DATE_FILES = ('../domain/query_dates.py', '../query/release_query.py', '../sources/haneoka/catalog_dates.py',
              '../sources/haneoka/song_release.py', '../query/song_query.py', '../query/card_catalog.py',
              '../query/chart_parameters.py')
CODE_FILES += DATE_FILES
QUERY_CODE_FILES += DATE_FILES
ARENA_HISTORY_FILES = ('../config.py', '../sources/arena_store.py', '../domain/arena_history.py',
                       '../query/arena_history.py', '../sources/arena_blocks.py',
                       '../sources/history_compression.py', 'arena_sampling.py')
CODE_FILES += ARENA_HISTORY_FILES
QUERY_CODE_FILES += ARENA_HISTORY_FILES
HANEOKA_ACCESS_FILES = ('../sources/haneoka/catalog_access.py', '../sources/haneoka/catalog.py',
                         '../sources/haneoka/catalog_assets.py', '../sources/haneoka/transport.py')
QUERY_CODE_FILES += ('../domain/regions.py', '../commands.py')
CODE_FILES += ('../domain/regions.py', '../commands.py')
QUERY_CODE_FILES += HANEOKA_ACCESS_FILES
CODE_FILES += HANEOKA_ACCESS_FILES
CODE_FILES += ('../natural_query/parser.py', '../domain/query_context.py', 'query_runtime.py', 'personal_runtime.py')
CODE_FILES += ('recovery_entry.py',)
CODE_FILES += ('hermes_chat.py', 'hermes_standby.py', 'hermes_worker.py')
CODE_FILES += ('activity_infographic.py', '../domain/activity_infographic.py',
               '../rendering/activity_infographic.py', '../sources/activity_infographic_store.py',
               '../domain/activity_guide.py', '../domain/trial_route.py', '../sources/haneoka/guide_extras.py',
               '../rendering/guide_canvas.py', '../rendering/guide_rewards.py',
               '../sources/haneoka/activity_infographic.py', '../sources/haneoka/activity_infographic_engine.cjs')
CATALOG_QUERY_FILES = (
    '../data.py', '../query/info_filters.py', '../query/info_query.py', '../query/contracts/info.py',
    '../query/activity_query.py', '../query/gacha_query.py', '../query/character_query.py',
    '../sources/haneoka/schedule_notices.py', '../rendering/profile_html.py',
    '../rendering/card_board.py', '../rendering/card_list_html.py', '../rendering/card_rows.py',
    '../rendering/catalog_layout.py', '../rendering/character_layout.py', '../rendering/activity_sheet.py',
    '../rendering/event_gacha_html.py', '../rendering/event_gacha_layout.py', '../rendering/gacha_sheet.py',
    '../rendering/song_html.py', '../rendering/song_layout.py',
)
RANKING_FILES = (
    'watch_reply.py', '../domain/player_watch.py', '../domain/watch_records.py', '../domain/ranking_changes.py',
    '../domain/public_queries.py', '../domain/total_rankings.py',
    '../query/event_cutoff_query.py', '../query/public_queries.py', '../query/arena_overview.py',
    '../query/player_watch.py', '../query/watch_arena.py', '../query/watch_request.py',
    '../query/ranking_periods.py', '../query/ranking_positions.py',
    '../sources/cutoff_history.py', '../sources/player_observations.py', '../sources/total_rankings.py',
    '../sources/haneoka/arena_profiles.py', '../sources/haneoka/event_cutoffs.py',
    '../sources/haneoka/public_queries.py', '../sources/haneoka/total_history.py',
    '../rendering/arena_layout.py', '../rendering/arena_rank_html.py',
    '../rendering/arena_panels.py', '../rendering/arena_panels_pillow.py',
    '../rendering/cutoff_html.py', '../rendering/event_cutoff_visuals.py',
    '../rendering/player_watch.py', '../rendering/watch_pillow.py',
    '../rendering/ranking_html_assets.py', '../rendering/ranking_layout.py', '../rendering/ranking_pillow.py',
)
CODE_FILES += CATALOG_QUERY_FILES + RANKING_FILES
QUERY_CODE_FILES += CATALOG_QUERY_FILES + RANKING_FILES
CODE_FILES += ('../domain/calculator.py',)
