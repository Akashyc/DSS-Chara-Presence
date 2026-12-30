"""Exercise shared MOSS downloads and removals without accessing the studio's files."""
from collections import deque
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from modules.voice.server import app, prepare
from modules.voice.server.catalog import Asset, Model


class MossInstallTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        check = prepare.check_location
        self.enterContext(patch.object(prepare, "check_location", lambda path, *args: check(path, root)))
        self.downloads = []

        def asset(name):
            return Asset(root / name, len(name), hashlib.sha256(name.encode()).hexdigest(), "")

        def read(client, file, start, end):
            self.downloads.append((file.path.name, start))
            return file.path.name.encode()[start:end]

        self.codec, self.tables = asset("codec"), asset("tables")
        self.first, self.small, self.large = "moss-q4km", "moss-split-q4km", "moss-split-q5km"
        variants = {
            self.first: Model("first", "", "", [asset("first.gguf"), self.codec]),
            self.small: Model("small", "", "", [asset("small.gguf"), self.codec, self.tables]),
            self.large: Model("large", "", "", [asset("large.gguf"), self.codec, self.tables]),
        }
        self.enterContext(patch.multiple(prepare, CATALOG=variants, MOSS_VARIANTS=variants,
                                        pending=deque(), states={}, PORTABLE=False, _digest_cache={},
                                        _digest_dirty=False, _save_digest_cache=lambda: None,
                                        read_chunk=read, saved_proxy=lambda: "", moss_ready=lambda split: True))
        for key in variants:
            prepare.scan(key)

    def test_shared_download_and_last_user(self):
        prepare.install(self.first)
        self.assertEqual(prepare.states[self.small], {
            "status": "missing", "missingFiles": [0, 2], "downloadSize": len("small.gguftables")})
        prepare.install(self.small)
        prepare.install(self.large)
        self.assertEqual(self.downloads.count(("codec", 0)), 1)
        self.assertEqual(self.downloads.count(("tables", 0)), 1)
        self.assertEqual(prepare.states[self.small]["removeFiles"], [0])
        unknown = self.tables.path.with_name("user-note")
        unknown.write_bytes(b"keep")
        prepare.remove(self.small, [0])
        self.assertEqual(prepare.states[self.large]["removeFiles"], [0, 2])
        prepare.remove(self.large, [0, 2])
        self.assertFalse(self.tables.path.exists())
        self.assertTrue(self.codec.path.exists())
        prepare.remove(self.first, [0, 1])
        self.assertFalse(self.codec.path.exists())
        self.assertEqual(unknown.read_bytes(), b"keep")

    def test_cancel_during_another_versions_resume(self):
        main = prepare.CATALOG[self.small].files[0]
        prepare.partial_path(main).write_bytes(b"small")
        prepare.partial_path(self.tables).write_bytes(b"tab")
        prepare.scan(self.small)
        self.assertEqual(prepare.states[self.small]["status"], "paused")
        prepare.transfer(self.large, "download")
        prepare.transfer(self.large, "cancel")
        prepare.install(self.small)
        self.assertEqual(self.downloads, [("small.gguf", 5), ("codec", 0), ("tables", 3)])
        self.assertEqual(prepare.states[self.large]["missingFiles"], [0])

    def test_paused_queue_does_not_become_an_installed_model(self):
        prepare.transfer(self.large, "download")
        prepare.transfer(self.large, "pause")
        prepare.install(self.small)
        self.assertEqual(prepare.states[self.large]["status"], "paused")
        self.assertEqual(prepare.states[self.large]["downloadSize"], len("large.gguf"))
        prepare.transfer(self.large, "cancel")
        self.assertEqual(prepare.states[self.large]["status"], "missing")
        self.assertTrue(self.tables.path.exists())

    def test_stale_removal_does_not_change_selection(self):
        prepare.install(self.first)
        old = prepare.states[self.first]["removeFiles"]
        prepare.transfer(self.small, "download")
        self.assertEqual(prepare.states[self.first]["removeFiles"], [0])
        with patch.object(app, "active", self.first), patch.object(app, "select") as select:
            request = Mock(path="/api/delete")
            app.Studio.model_call(request, self.first, {"active": self.first, "removeFiles": old})
            self.assertEqual(request.reply.call_args.args[0], 409)
            select.assert_not_called()
        self.assertTrue(self.codec.path.exists())
