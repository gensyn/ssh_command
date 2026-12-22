import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "sync_asyncssh.py"
SPEC = importlib.util.spec_from_file_location("sync_asyncssh", SCRIPT)
sync_asyncssh = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync_asyncssh)


class TestSyncAsyncssh(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.upstream = root / "upstream.txt"
        self.manifest = root / "manifest.json"
        self.requirements = root / "requirements.txt"
        self.upstream.write_text("other==1.0\nasyncssh==2.20.0\n", encoding="utf-8")
        self.manifest.write_text(
            '{\n  "requirements": ["asyncssh>=2.24.0"]\n}\n', encoding="utf-8"
        )
        self.requirements.write_text("asyncssh>=2.24.1\n", encoding="utf-8")

    def sync(self):
        sync_asyncssh.sync(self.upstream, self.manifest, self.requirements)

    def test_syncs_minimum_version_and_is_idempotent(self):
        self.sync()
        self.assertEqual(json.loads(self.manifest.read_text())["requirements"], ["asyncssh>=2.20.0"])
        self.assertEqual(self.requirements.read_text(), "asyncssh>=2.20.0\n")
        before = (self.manifest.read_text(), self.requirements.read_text())
        self.sync()
        self.assertEqual(before, (self.manifest.read_text(), self.requirements.read_text()))

    def test_replaces_existing_exact_pins(self):
        self.manifest.write_text('{"requirements": ["asyncssh==2.20.0"]}', encoding="utf-8")
        self.requirements.write_text("asyncssh==2.20.0\n", encoding="utf-8")
        self.sync()
        self.assertEqual(json.loads(self.manifest.read_text())["requirements"], ["asyncssh>=2.20.0"])
        self.assertEqual(self.requirements.read_text(), "asyncssh>=2.20.0\n")

    def test_rejects_missing_or_ambiguous_upstream_pin(self):
        for content in (
            "other==1.0\n",
            "asyncssh>=2.0\n",
            "asyncssh==2.0\nasyncssh==3.0\n",
            "asyncssh==2.0\nasyncssh>=3.0\n",
        ):
            with self.subTest(content=content):
                self.upstream.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.sync()
                self.assertIn("asyncssh>=2.24.0", self.manifest.read_text())
                self.assertEqual(self.requirements.read_text(), "asyncssh>=2.24.1\n")

    def test_rejects_invalid_local_requirements_without_writing(self):
        self.requirements.write_text("other==1.0\n", encoding="utf-8")
        original_manifest = self.manifest.read_text()
        with self.assertRaises(ValueError):
            self.sync()
        self.assertEqual(self.manifest.read_text(), original_manifest)
        self.assertEqual(self.requirements.read_text(), "other==1.0\n")

    def test_rejects_duplicate_manifest_requirements(self):
        self.manifest.write_text(
            '{"requirements": ["asyncssh>=2.0", "asyncssh"]}', encoding="utf-8"
        )
        original_manifest = self.manifest.read_text()
        with self.assertRaises(ValueError):
            self.sync()
        self.assertEqual(self.manifest.read_text(), original_manifest)
        self.assertEqual(self.requirements.read_text(), "asyncssh>=2.24.1\n")
