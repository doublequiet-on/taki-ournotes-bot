import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

path = Path(__file__).resolve().parents[1] / "scripts" / "check_doc_links.py"
spec = importlib.util.spec_from_file_location("check_doc_links", path)
links = importlib.util.module_from_spec(spec)
spec.loader.exec_module(links)


class DocLinksTests(unittest.TestCase):
    def test_paths_are_case_sensitive_and_must_be_published_in_git(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            notes = root / "docs" / "文件 A.md"
            notes.write_text("# 资料\n", encoding="utf-8")
            (root / "untracked").touch()
            (root / "README.md").write_text(
                "[ok](docs/%E6%96%87%E4%BB%B6%20A.md#section) [dir](docs/)\n"
                "[base]: <docs/文件 A.md>\n"
                "[bad](Docs/) [private](untracked) [outside](../outside)\n"
                "[local](file:///tmp/notes) [drive](C:/private/note)\n"
                "\x60[example](missing)\x60 [web](https://example.org) [here](#x)\n"
                "~~~md\n[example](missing)\n~~~\n", encoding="utf-8")
            self.assertEqual(list(links.problems(root, {"README.md", "docs/文件 A.md"})), [
                "README.md:3: Docs/", "README.md:3: untracked", "README.md:3: ../outside",
                "README.md:4: file:///tmp/notes", "README.md:4: C:/private/note",
            ])
