import unittest
from unittest.mock import patch, AsyncMock, Mock
from types import SimpleNamespace

from ournotes_bot.commands import HELP_TEXTS, command_help, handle_command
from ournotes_bot.platforms.qq.menu import GROUP_PANEL_ITEMS, MENU_ITEMS, MENU_NAME, PANEL_ITEMS


def display_width(value: str) -> int:
    return sum(2 if ord(character) > 127 else 1 for character in value)


class MenuLimitsTests(unittest.TestCase):
    def test_backend_cli_dispatches_before_opening_local_query_resources(self):
        from ournotes_bot.main import main

        args = ["ournotes", "backend", "--instance-id", "demo", "--app-id", "demo-app", "--state-dir", "offline"]
        settings = SimpleNamespace()
        with patch("sys.argv", args), patch("ournotes_bot.main.Settings.from_env", return_value=settings), \
             patch("ournotes_bot.application.backend_bootstrap.run_backend") as backend, \
             patch("ournotes_bot.main.run_local") as local, patch("ournotes_bot.application.data_owner.DataOwner") as owner:
            main()
        backend.assert_called_once()
        actual_args, actual_settings = backend.call_args.args
        self.assertEqual((actual_args.instance_id, actual_args.app_id, actual_args.state_dir),
                         ("demo", "demo-app", "offline"))
        self.assertIs(actual_settings, settings)
        local.assert_not_called()
        owner.assert_not_called()

    def test_startup_reports_data_and_credential_errors_before_qq_connection(self):
        from contextlib import ExitStack, redirect_stderr
        import io
        from ournotes_bot.main import main, DataError

        settings = Mock(app_id="", app_secret="")
        for args, code, data_failure in ((["bot"], 1, True), (["query", "/帮助"], 1, True),
                                        (["bot"], 2, False), (["setup-menu"], 2, False)):
            with self.subTest(args=args, code=code), ExitStack() as stack:
                stack.enter_context(patch("sys.argv", ["ournotes", *args]))
                stack.enter_context(patch("ournotes_bot.main.Settings.from_env", return_value=settings))
                stack.enter_context(patch("ournotes_bot.application.data_owner.DataOwner"))
                stack.enter_context(patch("ournotes_bot.sources.cutoff_history.configure_sources"))
                stack.enter_context(patch("ournotes_bot.main.AIQueryParser"))
                repo = stack.enter_context(patch("ournotes_bot.main.SongRepository")).return_value
                connect = stack.enter_context(patch("ournotes_bot.platforms.qq.qq.run_bot"))
                menu = stack.enter_context(patch("ournotes_bot.platforms.qq.menu.setup_menu"))
                if data_failure:
                    repo.load.side_effect = DataError("offline fixture")
                errors = stack.enter_context(redirect_stderr(io.StringIO()))
                with self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, code)
                self.assertIn("数据初始化失败" if data_failure else "QQ_APP_SECRET", errors.getvalue())
                connect.assert_not_called()
                menu.assert_not_called()

    def test_menu_setup_does_not_load_game_data_or_ai(self):
        from ournotes_bot.main import main
        with patch('sys.argv', ['ournotes', 'setup-menu']), \
             patch('ournotes_bot.main.Settings.from_env', return_value=SimpleNamespace(app_id='fake', app_secret='fake')), \
             patch('ournotes_bot.main.SongRepository') as repository, \
             patch('ournotes_bot.main.AIQueryParser') as ai, \
             patch('ournotes_bot.platforms.qq.menu.setup_menu', new_callable=AsyncMock, return_value=[]) as setup:
            main()
        setup.assert_awaited_once_with('fake', 'fake')
        repository.assert_not_called()
        ai.assert_not_called()

    def test_qq_menu_limits(self):
        self.assertLessEqual(len(MENU_ITEMS), 5)
        self.assertLessEqual(display_width(MENU_NAME), 10)
        for item in MENU_ITEMS:
            self.assertLessEqual(display_width(item["name"]), 10)

    def test_panel_only_advertises_supported_commands(self):
        self.assertEqual(
            {item["name"] for item in PANEL_ITEMS},
            {"查谱面", "查曲", "查榜线", "查卡", "查留影卡", "查", "聊", "数据状态", "帮助", "介绍",
             "继续", "详情", "主服务器", "查活动", "一图流", "查卡池", "查角色", "查激奏舞台", "查激奏榜线"},
        )
        for item in PANEL_ITEMS:
            self.assertLessEqual(display_width(item["name"]), 14)
            self.assertLessEqual(display_width(item["desc"]), 30)

    def test_help_index_points_to_each_localized_guide(self):
        from ournotes_bot.domain.command_help import GUIDES, Guide

        for locale, head, sample in (("zh", "帮助", "查曲"), ("en", "help", "song"), ("ja", "ヘルプ", "曲")):
            index = handle_command("/" + head, None)
            self.assertIn(f"/{head} {sample}", index.splitlines()[0])
            self.assertNotIn("EX24", index)
            topics = [word for row in index.splitlines()[2:] for word in row.split() if word.startswith("/")]
            resolved = [command_help(f"{head} {topic}") for topic in topics]
            self.assertCountEqual(resolved, GUIDES[locale].values())
            for topic, guide in zip(topics, resolved):
                with self.subTest(locale=locale, topic=topic):
                    text = handle_command(f"/{head} {topic[1:]}", None)
                    self.assertIn(topic, text)
                    self.assertLess(len(text), 1700)
                    if isinstance(guide, Guide):
                        self.assertEqual(guide.command, topic)
                        self.assertEqual(text, guide.text())
                    else:
                        self.assertIn(topic, ("/查卡面", "/查留影卡面"))
                        self.assertEqual(len(text.splitlines()), 1)

    def test_group_panel_covers_chinese_help_within_qq_limits(self):
        names = [item["name"] for item in GROUP_PANEL_ITEMS]
        self.assertEqual(len(names), len(set(names)))
        self.assertLessEqual(len(names), 20)
        self.assertEqual(set(names), {
            "查曲", "查谱面", "查榜线", "查卡", "查留影卡", "查卡面",
            "查留影卡面", "查", "聊", "数据状态", "查激奏舞台", "查激奏榜线",
            "帮助",
            "继续", "详情", "主服务器", "查活动", "一图流", "查卡池", "查角色",
        })
        for item in GROUP_PANEL_ITEMS:
            self.assertIn("/" + item["name"], HELP_TEXTS["zh"].split())
            self.assertLessEqual(display_width(item["name"]), 14)
            self.assertLessEqual(display_width(item["desc"]), 30)
        self.assertIn("/介绍", HELP_TEXTS["zh"])


class PanelUpdateTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_install_replaces_stale_panels_then_is_idempotent(self):
        from ournotes_bot.platforms.qq import menu
        calls = []
        panels = {scope: {"panel_id": scope, "panel": {
            "remark": "ournotes-qq-bot-" + scope, "items": [
                item for item in (GROUP_PANEL_ITEMS if scope == "group" else PANEL_ITEMS)
                if item["name"] not in {"查榜线", "一图流"}] + [
                    {"type": "command", "name": "查玩家", "desc": "按公开ID查询四服玩家资料与名片"}]}}
            for scope in ("c2c", "group")}
        panels["group"]["panel"]["items"].append({"type": "command", "name": "查缩写", "desc": "查昵称"})

        class Response:
            status = 200
            def __init__(self, body): self.body = body
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def json(self, **kwargs): return self.body
        class Session:
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            def request(self, method, url, **kwargs):
                calls.append((method, url, kwargs))
                if method == "PUT":
                    panels[url.rsplit("/", 1)[1]]["panel"] = kwargs["json"]["panel"]
                    return Response({})
                if url.endswith("/v2/panels"):
                    return Response({"records": [panels[kwargs["params"]["scope"]]]})
                return Response({"menu": {"items": [{"type": "menu", "name": MENU_NAME,
                                                    "sub_menu_items": MENU_ITEMS}]}})
        token = Mock(update_access_token=AsyncMock(), get_string=Mock(return_value="fake"))
        with patch.object(menu, "Token", return_value=token), \
             patch.object(menu.aiohttp, "ClientSession", return_value=Session()):
            await menu.setup_menu("fake", "fake")
            await menu.setup_menu("fake", "fake")
        writes = [(method, url, kwargs) for method, url, kwargs in calls if method != "GET"]
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[0][:2], ("PUT", menu.BASE + "/v2/panels/c2c"))
        self.assertEqual(writes[1][:2], ("PUT", menu.BASE + "/v2/panels/group"))
        self.assertEqual(writes[0][2]["json"]["panel"]["items"], PANEL_ITEMS)
        self.assertEqual(writes[1][2]["json"]["panel"]["items"], GROUP_PANEL_ITEMS)
        self.assertEqual(panels["c2c"]["panel"]["items"], PANEL_ITEMS)


if __name__ == "__main__":
    unittest.main()
