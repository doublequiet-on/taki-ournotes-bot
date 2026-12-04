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
