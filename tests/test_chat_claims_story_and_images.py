"""Boundary cases for the story import, story search, and quoted image cache."""

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_platform_boundary
from ournotes_bot.application.story_service import StoryService
from ournotes_bot.domain.chat_images import Attachment, ImageError, LoadedImage
from ournotes_bot.domain.story import StoryError
from ournotes_bot.sources.chat_images import ImageCache
from ournotes_bot.sources.story_files import canonical, source_content_hash


class StoryCandidateTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "fixture.json"
        self.service = StoryService(Path(directory.name) / "story")
        self.bundle = test_platform_boundary.StoryPublicationTests().bundle()

    def publish(self):
        self.bundle["sources"][0]["content_sha256"] = source_content_hash(self.bundle["scenes"])
        self.path.write_text(json.dumps(self.bundle, ensure_ascii=False), encoding="utf-8")
        return self.service.import_bundle(self.path, allow_fixture=True)

    def publish_references(self, rows):
        # Keep each synthetic reference independent, without any neighbors.
        source = self.bundle['sources'][0]
        seed = self.bundle['scenes'][0]
        self.bundle.update(sources=[], scenes=[], aliases={})
        for key, kind, work, chapter, title, text in rows:
            scene = dict(seed, scene_id=key+'-scene', source_id=key, title=title, chapter=chapter,
                         participants=[title], previous_scene=None, next_scene=None,
                         utterances=[dict(seed['utterances'][0], speaker=title, translation=text)])
            metadata = dict(source, source_id=key, source_kind=kind, work=work,
                            content_sha256=source_content_hash([scene]), use_scope='permitted_local')
            self.bundle['sources'].append(metadata)
            self.bundle['scenes'].append(scene)
        self.service.import_value(self.bundle)

    def test_facts_distinguish_adaptation_episode_source_and_spoiler_scope(self):
        from ournotes_bot.application.persona import explicit_evidence_route, public_story_subject
        from ournotes_bot.application.chat_topics import avoid_spoilers, web_excluded

        self.publish_references((
            ('series', 'official_summary', "It's MyGO!!!!!", '第2话', 'MyGO 动画第2话', '第2集简介'),
            ('intro', 'official_summary', "It's MyGO!!!!!", '作品导读', 'MyGO 动画', 'MyGO 无剧透简介'),
            ('film', 'official_summary', "剧场版 It's MyGO!!!!!", '第2话', 'MyGO 电影', '电影版'),
            ('game', 'official_original', 'Our Notes', '主线第2话', 'MyGO 主线第2话', '主线原文'),
            ('find', 'official_summary', 'Our Notes', '主线第3话', 'MyGO 主线第3话', '发现了春日影'),
            ('play', 'official_summary', 'Our Notes', '主线第4话', 'MyGO 主线第4话', '演奏《春日影》'),
            ('pair', 'official_original', 'Our Notes', '絆ストーリー／燈&立希2', '灯和立希羁绊2', '羁绊原文'),
            ('fan', 'fan_analysis', "It's MyGO!!!!!", '第2话', 'MyGO 看法', '只在讨论中提到春日影'),
        ))
        def sources(text):
            hits = self.service.search(text, facts_only=True)
            return [item['scene_id'] for item in hits['items']]

        self.assertEqual(explicit_evidence_route('MyGO动画第2集讲什么？'), 'story_fact')
        for text in ('MyGO 第2集太好看了！', 'MyGO 第2集你最喜欢谁？', '谁陪我看 MyGO 第七集',
                     '我没看 MyGO 第3集就别说了', '帮我仿写 MyGO 第2集的对白',
                     '为什么我看MyGO第三集一直哭？', 'MyGO第七集谁最可爱？', 'MyGO第3集插曲游戏里什么难度？',
                     'ON立希和爱音生日池抽卡保底分别是多少？', '立希生日卡的技能是什么？'):
            self.assertFalse(explicit_evidence_route(text), text)
        self.assertEqual(public_story_subject('ON 里伊泽枣跟汐见萤的 CV 各是谁？'), '配音名单')
        question = 'MyGO 动画第七集“为什么要演奏春日影”这句是谁对谁说的？'
        self.assertEqual(public_story_subject(question), '这句台词的出处')
        self.assertFalse(web_excluded(question))
        self.assertTrue(avoid_spoilers('给个不带剧透的介绍'))
        self.assertEqual(sources('不剧透介绍一下 MyGO'), ['intro-scene'])
        self.assertEqual(sources('MyGO 第2集讲什么，别剧透后面'), ['series-scene'])
        self.assertFalse(sources('我还没看到 MyGO 第2集，别剧透后面'))
        self.assertFalse(sources('只看到 MyGO 第2集开头，不要剧透'))
        self.assertEqual(sources('MyGO 电影第2集讲什么？'), ['film-scene'])
        self.assertEqual(sources('ON MyGO 主线第2话的原文'), ['game-scene'])
        self.assertEqual(sources('MyGO 主线第2话的原文'), ['game-scene'])
        self.assertEqual(sources('ON MyGO 主线第几话演春日影？')[0], 'play-scene')
        self.assertFalse(sources('ON MyGO 主线一共几话？'))
        self.assertEqual(sources('ON 灯和立希羁绊第2话的原文'), ['pair-scene'])
        self.assertFalse(sources('只用官网资料，MyGO 动画第2话提到春日影吗？'))
        self.assertFalse(sources('仅限原作对白，MyGO 动画第2集说了什么？'))
        self.assertFalse(sources('MyGO 动画第12集说了什么？'))

    def test_seen_episode_requires_a_completed_episode_and_clear_spoiler_boundary(self):
        from ournotes_bot.query.story_retrieval import avoid_spoilers, seen_episode_query

        self.assertIn('第六集', seen_episode_query('看完 MyGO 第六集，谁说要入团？第七集开始别剧透'))
        self.assertIn('第三集', seen_episode_query('我看完 MyGO 第三集了，灯遇到花时读几年级？后面别剧透。'))
        self.assertIn('第3話', seen_episode_query('看完 MyGO 第3話，燈當時讀幾年級？別劇透後面'))
        self.assertEqual(seen_episode_query('刚看到 MyGO 第三集一半，灯读初几？后面别剧透'), '')
        for partial in ('MyGO 第三集花那里我只看到一半，灯是几年级？别往后讲。',
                        '第三集才看到一半，灯读几年级？', '剛看了半集 MyGO，燈讀幾年級？',
                        '看完 MyGO 第3話，燈讀幾年級？別再往後說。',
                        'MyGO 第三集還沒看完，花是哪一種？', 'MyGO 第三集前半段，后面的先别说'):
            self.assertTrue(avoid_spoilers(partial), partial)
        for text in ('公告只看了一半，帮我查官网', '第三集的收视率减了一半', '新曲听了一半，谁唱的？'):
            self.assertFalse(avoid_spoilers(text), text)
        self.assertEqual(seen_episode_query('看完 MyGO 第三集的前半集，别往后讲'), '')
        self.assertIn('第3話', seen_episode_query('看完 MyGO 第3話，燈讀幾年級？別再往後說。'))
        for done in ('MyGO 第三集完整看完了，灯被花吸引时是几年级？别往后讲。',
                     'MyGO 第三集我已經補完了，燈讀幾年級？別劇透。',
                     '我已经完整看完 MyGO 第三集，灯当时读几年级？别剧透后面。'):
            self.assertIn('第三集', seen_episode_query(done), done)
        for partial in ('MyGO 第三集看完了吗，灯读几年级？别剧透', 'MyGO 第三集同学看完了，灯读几年级？别剧透',
                        'MyGO 第三集预告我看完了，灯读几年级？别剧透', 'MyGO 第三集看完再告诉我谁登场，别剧透'):
            self.assertEqual(seen_episode_query(partial), '', partial)
        for text in ('刚看完 MyGO 第六集开头，是谁说的？别剧透', 'MyGO 第6集和第7集分别讲了什么？别剧透',
                     '刚看到 MyGO 第六集，谁要入团？别剧透', '看完 MyGO 第6集，谁要入团？第5集开始别剧透',
                     '看完 MyGO 第六集，是谁？第十十集开始别剧透', '刚看完 MyGO 第6集太难过了，不要剧透',
                     '我看完MyGO第六集预告了，谁说要入团？别剧透后面', '我只看完MyGO前五集想知道第六集谁登场，别剧透',
                     '等我看完MyGO第六集再告诉我是谁，别剧透', '我看完MyGO第六集，谁说要入团？只要日语台词，别剧透后面'):
            self.assertEqual(seen_episode_query(text), '', text)

    def test_only_explicit_unlisted_credit_on_the_profile_page_is_evidence(self):
        self.publish_references((
            ('one', 'official_summary', 'Our Notes', '人物介绍', '藤都子', '此角色页未另列 CV。'),
            ('two', 'official_summary', 'Our Notes', '人物介绍', '汐见萤', 'CV.合成姓名'),
            ('three', 'official_summary', 'Our Notes', '人物介绍', '椎名立希', '没有相关资料。'),
        ))
        def ids(q):
            return [r['scene_id'] for r in self.service.search(q, facts_only=True)['items']]

        self.assertEqual(ids('光看 ON 官网角色页，藤都子和汐见萤的 CV 栏都能填满吗？'),
                         ['one-scene', 'two-scene'])
        self.assertFalse(ids('ON 藤都子的配音是谁？'))
        self.assertFalse(ids('列出藤都子的声优是谁'))
        self.assertFalse(ids('ON 官网角色页给立希列了 CV 吗？'))

    def test_cast_names_and_field_survive_clause_boundaries_and_inverted_questions(self):
        from ournotes_bot.application.persona import explicit_evidence_route

        self.publish_references((
            ('first', 'official_summary', 'Our Notes', '人物介绍', '琴平凪', 'CV.甲'),
            ('second', 'official_summary', 'Our Notes', '人物介绍', '和泉朋花', 'CV.乙'),
            ('band', 'official_summary', 'Our Notes', '乐队介绍', '琴平凪和和泉朋花', '两位的爱好'),
        ))
        for text in ('核对下 ON 的配音表，琴平凪和和泉朋花，乙填谁那行？',
                     'ON 里谁给琴平凪配的，和泉朋花呢？', '琴平凪跟和泉朋花谁是乙配的？'):
            with self.subTest(text=text):
                self.assertEqual(explicit_evidence_route(text), 'story_fact')
                rows = self.service.search(text, facts_only=True)['items']
                self.assertEqual([r['scene_id'] for r in rows], ['first-scene', 'second-scene'])
        self.assertFalse(explicit_evidence_route('这是谁给立希配的队伍？'))

    def test_reverse_credit_needs_name_on_the_same_profile(self):
        from ournotes_bot.application.persona import explicit_evidence_route

        self.publish_references((
            ('first', 'official_summary', 'Our Notes', '人物介绍', '汐见萤', 'CV.测试甲。朋友喜欢测试乙。'),
            ('second', 'official_summary', 'Our Notes', '人物介绍', '伊泽枣', 'CV.测试乙'),
        ))
        for text, expected in (('测试乙配谁来着，ON 里的？', ['second-scene']),
                               ('汐見螢和伊澤棗，兩位的 CV 各是誰？', ['first-scene', 'second-scene'])):
            self.assertEqual(explicit_evidence_route(text), 'story_fact')
            rows = self.service.search(text, facts_only=True)['items']
            self.assertEqual([r['scene_id'] for r in rows], expected)
        for text in ('ON 里爱音跟立希的卡放一起怎么配队？', '给立希配队时这张卡是谁配的技能？',
                     '角色的同人配音里模仿立希的那位是谁？'):
            self.assertFalse(explicit_evidence_route(text), text)

    def test_cross_media_design_needs_a_matching_band_and_an_actual_design_source(self):
        from ournotes_bot.application.persona import explicit_evidence_route
        from ournotes_bot.application.chat_topics import independent_topics

        self.publish_references((
            ('art', 'official_summary', 'Our Notes', '动画联动', 'MyGO 乐队形象', '动画的衣装出现在游戏视觉图。'),
            ('other', 'official_summary', 'Our Notes', '动画联动', 'Ave Mujica', '动画播出后发布了新公告。'),
        ))
        text = 'MyGO 动画那套衣服在 ON 也看得到吗？是说剧情都一样吗？'
        self.assertEqual(explicit_evidence_route(text), 'story_fact')
        self.assertFalse(independent_topics(text))
        rows = self.service.search(text, facts_only=True)['items']
        self.assertEqual([r['scene_id'] for r in rows], ['art-scene'])
        self.assertFalse(self.service.search(text.replace('MyGO', 'Ave Mujica'), facts_only=True)['items'])
        self.assertFalse(explicit_evidence_route('MyGO 动画那套衣服你觉得好看吗？'))

    def test_classmates_can_share_one_source_when_a_profile_is_missing(self):
        self.publish_references((
            ('one', 'official_summary', 'Our Notes', '人物介绍', '八幡海铃', '海铃和立希同班'),
            ('pair', 'official_summary', 'Our Notes', '关系', '海铃与初华', '八幡海铃与三角初华同班'),
        ))
        hits = self.service.search('海铃和初华同班有出处吗？', facts_only=True)
        self.assertEqual([hit['scene_id'] for hit in hits['items']], ['pair-scene'])
        self.assertNotIn('subject_count', hits)

    def test_named_introductions_use_their_own_profiles(self):
        from ournotes_bot.application.persona import explicit_evidence_route, public_story_subject

        self.publish_references((
            ('a','official_summary','Our Notes','人物介绍','千早爱音','兴趣是看美妆视频。'),
            ('b','official_summary','Our Notes','人物介绍','祐天寺若麦','发布美妆视频。'),
            ('c','official_summary','Our Notes','人物介绍','滨崎茉幌','有两位青梅竹马，简介未写名字。'),
            ('d','official_summary','Our Notes','主线','爱音和若麦','茉幌和两位青梅竹马聊起美妆视频。'),
            ('e','official_summary','Our Notes','乐队介绍','MyGO!!!!!','朋克摇滚。'),
            ('f','official_summary','Our Notes','乐队介绍','一家Dumb Rock!','放克律动。')))
        for question, kind, expected in (
                ('ON 里爱音和若麦都跟美妆视频有点关系？她俩各自的介绍怎么写的？','角色介绍',{'a-scene','b-scene'}),
                ('ON 濱崎茉幌有幾個青梅竹馬？她自己那頁簡介有說是誰嗎？','角色介绍',{'c-scene'}),
                ('照 ON 乐队介绍，MyGO 和一家团是什么曲风？','乐队介绍',{'e-scene','f-scene'})):
            with self.subTest(question=question):
                self.assertEqual(explicit_evidence_route(question),'story_fact')
                self.assertEqual(public_story_subject(question),kind)
                found = self.service.search(question, facts_only=True)
                self.assertEqual({r['scene_id'] for r in found['items']},expected)
        for question in ('我想给爱音写一段个人简介', '若麦的同人简介怎么编？', 'MyGO 动画第 1 集的简介是什么？'):
            self.assertNotEqual(public_story_subject(question), '角色介绍')

    def test_profile_evidence_reads_each_person_within_the_same_budget(self):
        from ournotes_bot.application.chat_agent import ChatAgent

        self.publish_references(tuple(
            (key, 'official_summary', 'Our Notes', '人物介绍', name, name+'的学校与班级')
            for key, name in (('a', '八幡海铃'), ('b', '椎名立希'), ('c', '三角初华'))))
        agent = object.__new__(ChatAgent)
        agent.story = self.service
        question = 'ON 八幡 海铃、立希和初华各在哪个班？'
        for limit, expected in ((3, ['a-scene', 'b-scene']), (4, ['a-scene', 'b-scene', 'c-scene'])):
            status, result = agent.read_story_fact(question, tool_limit=limit)
            self.assertEqual(status, 'ok')
            self.assertEqual(result['_operations'], limit)
            self.assertEqual([s['scene_id'] for s in result['scenes']], expected)
            self.assertEqual(len(result['evidence_read']), len(expected))
            if limit == 3:
                self.assertIn('一部分', result['coverage_note'])
        self.assertFalse(self.service.search('ON 海铃和立希的羁绊原文有提到班级吗？', facts_only=True)['items'])

    def test_source_hash_covers_ordered_scenes_and_revision_covers_full_bundle(self):
        def expected_hash(value):
            encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

        original = self.publish()["source_revision"]
        scene_hash = expected_hash(self.bundle["scenes"])
        self.assertEqual(self.bundle["sources"][0]["content_sha256"], scene_hash)
        self.assertEqual(original, expected_hash(self.bundle))
        self.assertNotEqual(source_content_hash(list(reversed(self.bundle["scenes"]))), scene_hash)
        self.bundle["sources"][0]["coverage_note"] += "来源内容另有人工复核"
        revised = self.publish()["source_revision"]
        self.assertNotEqual(revised, original)
        self.assertEqual(revised, expected_hash(self.bundle))
        self.assertEqual(self.bundle["sources"][0]["content_sha256"], scene_hash)

    def test_release_identity_binds_all_file_fields_and_revision(self):
        from ournotes_bot.application import story_service
        from types import SimpleNamespace

        revision = self.publish()["source_revision"]
        self.service.current()
        release = self.service.release_path(revision)
        info = release.lstat()
        fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
        self.assertEqual(self.service._current_cache[0], (revision, tuple(getattr(info, k) for k in fields)))
        lstat = Path.lstat
        for field in fields:
            with self.subTest(field=field):
                self.service.current()
                altered = {k: getattr(info, k) + (k == field) for k in fields}
                def observed(path):
                    return SimpleNamespace(st_mode=info.st_mode, **altered) if path == release else lstat(path)
                with patch.object(Path, "lstat", observed), patch.object(
                    story_service, "parse_bundle", wraps=story_service.parse_bundle
                ) as parse:
                    self.assertEqual(self.service.current().revision, revision)
                    parse.assert_called_once()

    def test_story_reader_checks_size_regular_files_and_revision_before_loading(self):
        from ournotes_bot.sources import story_files

        revision = self.publish()["source_revision"]
        release = self.service.release_path(revision)
        with patch.object(story_files, "MAX_BUNDLE_BYTES", release.stat().st_size - 1):
            with self.assertRaisesRegex(StoryError, "story_file"):
                story_files.read_json(release)
        with self.assertRaisesRegex(StoryError, "story_file"):
            story_files.read_json(release.parent)
        with patch.object(Path, "is_symlink", return_value=True):
            with self.assertRaisesRegex(StoryError, "story_file"):
                story_files.read_json(release)
        pointer = self.service.root / "current.json"
        pointer.write_text(json.dumps({"schema": "taki-story-pointer/1", "revision": "../fixture"}), encoding="utf-8")
        with self.assertRaisesRegex(StoryError, "story_revision"):
            self.service.current()

    def test_warm_cache_rechecks_pointer_and_withdrawal_journal_each_time(self):
        from ournotes_bot.application import story_service

        revision = self.publish()["source_revision"]
        self.service.withdraw("test-story", "fixture withdrawal")
        with patch.object(story_service, "read_json", wraps=story_service.read_json) as read:
            for _ in range(3):
                self.assertTrue(self.service.valid(revision, 1))
            filenames = [call.args[0].name for call in read.call_args_list]
            self.assertEqual(filenames.count("current.json"), 3)
            self.assertEqual(filenames.count("revocations.json"), 3)
            self.assertNotIn(revision + ".json", filenames)

    def test_untranslated_original_can_be_found_offline_without_semantic_or_network_service(self):
        import subprocess
        import sys

        self.publish()
        code = """import sys
def offline(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo'):
        raise RuntimeError('unexpected network lookup')
    if event == 'import' and args[0].split('.')[0] in ('torch','transformers','sentence_transformers'):
        raise RuntimeError('unexpected semantic model')
sys.addaudithook(offline)
from ournotes_bot.application.story_service import StoryService
service = StoryService(sys.argv[1])
item = service.search('练习')['items'][0]
assert service.read(item['handle'], before=0, after=0)['scenes'][0]['utterances'][0]['text_ja']
"""
        output = subprocess.run([sys.executable, "-B", "-c", code, str(self.service.root)],
                                capture_output=True, text=True)
        self.assertEqual(output.returncode, 0, output.stderr)

    def test_empty_release_and_missing_chapter_have_distinct_coverage(self):
        self.assertEqual(self.service.coverage(chapter='never-collected')['status'], 'not_available')
        self.publish()
        missing = self.service.coverage(chapter='never-collected')
        self.assertEqual(missing['status'], 'ok')
        self.assertEqual(missing['sources'], [])
        self.assertEqual(missing['scenes'], 0)

    def test_uncollected_sources_are_inventory_only_and_cannot_claim_scenes(self):
        source = self.bundle["sources"][0]
        states = ("pending_validation", "unavailable", "missing_source")
        for state in states:
            self.bundle["sources"].append(dict(source, source_id=state, work=state,
                coverage=state, content_sha256=None, acquired_at=None))
        original = self.publish()["source_revision"]
        for state in states:
            with self.subTest(coverage=state):
                coverage = self.service.coverage(work=state)
                self.assertEqual([(row["coverage"], row["scene_count"]) for row in coverage["sources"]], [(state, 0)])
                self.assertEqual(self.service.search("練習", filters={"work": state})["items"], [])
                self.bundle["scenes"][0]["source_id"] = state
                with self.assertRaisesRegex(StoryError, "story_scene_source"):
                    self.publish()
                self.bundle["scenes"][0]["source_id"] = source["source_id"]
                self.assertEqual(self.service.status()["source_revision"], original)

    def test_claim_and_persona_have_to_reference_present_material(self):
        self.bundle = test_platform_boundary.StoryPublicationTests().bundle(personas=True)
        self.publish()
        claim = self.bundle["claims"][0]
        for ids in ([], ["absent-scene"]):
            with self.subTest(scene_ids=ids), self.assertRaisesRegex(StoryError, "story_claim_source"):
                claim["source_scene_ids"] = ids
                self.publish()
        claim["source_scene_ids"] = ["scene-3"]
        self.bundle["personas"][0]["source_claim_ids"] = ["missing-claim"]
        with self.assertRaisesRegex(StoryError, "story_persona_source"):
            self.publish()

    def test_handles_only_read_published_scenes_and_keep_untranslated_lines(self):
        line = self.bundle["scenes"][0]["utterances"][0]
        line["translation"] = None
        self.publish()
        found = self.service.search("練習")
        first = next(row for row in found["items"] if row["scene_id"] == "scene-1")
        read = self.service.read(first["handle"], before=0, after=0)["scenes"][0]["utterances"][0]
        self.assertEqual((read["text_ja"], read["translation"], read["locator"]),
                         (line["text_ja"], None, line["locator"]))
        prefix, _, _ = first["handle"].rpartition(":")
        with self.assertRaisesRegex(StoryError, "story_handle"):
            self.service.read(prefix + ":not-an-imported-scene")
        with self.assertRaisesRegex(StoryError, "story_handle"):
            self.service.read(first["locator"])
        self.assertEqual(self.service.read("unknown:revision:scene-1")["status"], "stale")

    def test_import_scene_at_16000_utf8_bytes_and_reject_one_more(self):
        scene = self.bundle["scenes"][0]
        lines = scene["utterances"]
        lines.extend(dict(lines[0], order=i) for i in range(2, 5))
        for line in lines:
            line["text_ja"] = "界" * 1000
        needed = 16000 - len(canonical(scene).encode())
        self.assertGreater(needed, 0)
        for line in lines:
            extra = min(1000, needed)
            line["text_ja"] += "x" * extra
            needed -= extra
        self.assertEqual(len(canonical(scene).encode()), 16000)
        original = self.publish()["source_revision"]
        lines[-1]["text_ja"] += "x"
        with self.assertRaisesRegex(StoryError, "story_scene_capacity"):
            self.publish()
        self.assertEqual(self.service.status()["source_revision"], original)

    def test_search_items_at_12000_utf8_bytes_and_reject_one_more(self):
        prototype = self.bundle["scenes"][0]
        scenes = [
            dict(deepcopy(prototype), scene_id=f"item-{i}", previous_scene=None, next_scene=None)
            for i in range(10)
        ]
        self.bundle["scenes"] = scenes
        for scene in scenes:
            scene["participants"].extend([f"guest-{i}" for i in range(7)])
        self.publish()

        def search():
            return self.service.search("練習", limit=10)

        items = search()["items"]
        self.assertEqual(len(items), 10)
        self.assertTrue(all(len(item["participants"]) == 8 and item["participants_truncated"] for item in items))
        needed = 12000 - sum(len(canonical(item).encode()) for item in items)
        self.assertGreater(needed, 0)
        padding, remainder = divmod(needed, len(items))
        self.bundle["sources"][0]["uri"] += "x" * padding
        scenes[0]["locator"] += "x" * remainder
        self.publish()
        exact = search()
        self.assertEqual(sum(len(canonical(item).encode()) for item in exact["items"]), 12000)
        self.assertEqual(len(exact["items"]), 10)
        scenes[0]["locator"] += "x"
        self.publish()
        over = search()
        self.assertEqual(len(over["items"]), 9)
        self.assertTrue(over["truncated"])

    def test_import_preserves_4000_character_utterance_and_checks_speaker(self):
        line = self.bundle["scenes"][0]["utterances"][0]
        line["text_ja"] = "界" * 4000
        self.publish()
        handle = self.service.search("合成練習場面 1")["items"][0]["handle"]
        self.assertEqual(self.service.read(handle, before=0, after=0)["scenes"][0]["utterances"][0]["text_ja"],
                         line["text_ja"])
        line["text_ja"] += "界"
        with self.assertRaisesRegex(StoryError, "story_text"):
            self.publish()
        line.update(text_ja="練習", speaker="未登记")
        with self.assertRaisesRegex(StoryError, "story_speaker"):
            self.publish()

    def test_story_identifiers_use_ascii_and_at_most_100_characters(self):
        scene = self.bundle["scenes"][0]
        scene["scene_id"] = "A_.:-9" + "z" * 94
        self.bundle["scenes"][1]["previous_scene"] = scene["scene_id"]
        self.publish()
        for invalid in (scene["scene_id"] + "z", ".id", "立希", "id/other"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(StoryError, "story_id"):
                scene["scene_id"] = invalid
                self.publish()

    def test_cross_source_neighbors_are_rejected_even_when_bidirectional(self):
        scenes = self.bundle["scenes"]
        second = dict(self.bundle["sources"][0], source_id="other-source")
        self.bundle["sources"].append(second)
        scenes[-1]["source_id"] = "other-source"
        second["content_sha256"] = source_content_hash(scenes[-1:])
        self.bundle["sources"][0]["content_sha256"] = source_content_hash(scenes[:-1])
        self.path.write_text(json.dumps(self.bundle, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(StoryError, "story_adjacency"):
            self.service.import_bundle(self.path, allow_fixture=True)

    def test_301_utterances_rejected_before_scene_byte_validation(self):
        scene = self.bundle["scenes"][0]
        scene["utterances"] = [dict(scene["utterances"][0], order=i) for i in range(1, 302)]
        with self.assertRaisesRegex(StoryError, "story_utterances"):
            self.publish()

    def test_search_alias_limits_include_the_final_allowed_rewrite(self):
        self.bundle["aliases"] = {f"k{i:02d}": f"v{i:02d}" for i in range(17)}
        self.publish()
        keys = list(self.bundle["aliases"])
        exact = self.service.search(" ".join(keys[:16]))
        self.assertEqual(len(exact["query_rewrites"]), 16)
        with self.assertRaisesRegex(StoryError, "story_query_too_complex"):
            self.service.search(" ".join(keys))
        self.bundle["aliases"] = {"x": "a" * 100}
        self.publish()
        self.assertEqual(len(self.service.search("x" * 12)["rewritten_query"]), 1200)
        with self.assertRaisesRegex(StoryError, "story_query_too_complex"):
            self.service.search("x" * 12 + "a")


class ImageReferenceTests(unittest.TestCase):
    def test_conflicting_timestamp_or_attachment_keeps_original_reference(self):
        cache = ImageCache(wall_clock=lambda: 1000)
        attachment = Attachment("a", "https://multimedia.nt.qq.com.cn/download?token=test", "image/png")
        original = (attachment,)
        cache.remember("instance/app/group/a", "event", "speaker", 1000000, original)
        for stamp, attachments in ((999999, original), (1000000, (replace(attachment, id="b"),))):
            with self.subTest(stamp=stamp, attachment=attachments[0].id):
                with self.assertRaisesRegex(ImageError, "image_identity_mismatch"):
                    cache.remember("instance/app/group/a", "event", "speaker", stamp, attachments)
                saved = cache.get("instance/app/group/a", "event")
                self.assertEqual((saved.speaker_id, saved.timestamp_ms, saved.attachments),
                                 ("speaker", 1000000, original))

    def test_reference_repr_hides_download_url_and_image_bytes(self):
        attachment = Attachment("a", "https://multimedia.nt.qq.com.cn/download?token=private-test", "image/png")
        image = LoadedImage("a", "image/png", 1, 1, b"private-image-bytes")
        cache = ImageCache(wall_clock=lambda: 1000)
        cache.remember("instance/app/group/a", "event", "speaker", 1000000, [attachment], [image])
        saved = cache.get("instance/app/group/a", "event")
        self.assertEqual(saved.images[0].data, image.data)
        for value in (attachment, image, saved):
            self.assertNotIn(attachment.url, repr(value))
            self.assertNotIn("private-image-bytes", repr(value))
