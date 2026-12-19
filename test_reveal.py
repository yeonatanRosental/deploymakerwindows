"""Exercise local RAR selection and configuration without a desktop or network."""
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import packer
import server


SERVICE_KEY = "CODE_WHITENING_SERVICE_URL"
SERVICE_URL = "https://service.example.org/"


class ServiceConfiguration(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop(SERVICE_KEY, None)
        self.config = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings"

    def test_missing_or_blank_setting_keeps_downloads(self):
        self.assertEqual(server.load_code_whitening_service_url(self.config), "")
        self.config.write_text(f"{SERVICE_KEY}=\n")
        self.assertEqual(server.load_code_whitening_service_url(self.config), "")

    def test_process_setting_takes_precedence_even_when_blank(self):
        self.config.write_text(f"# optional\nOTHER=unused\n{SERVICE_KEY}={SERVICE_URL}\n")
        self.assertEqual(server.load_code_whitening_service_url(self.config), SERVICE_URL)
        override = "https://alternate.example.org:8443/submit"
        os.environ[SERVICE_KEY] = override
        self.assertEqual(server.load_code_whitening_service_url(self.config), override)
        os.environ[SERVICE_KEY] = ""
        self.assertEqual(server.load_code_whitening_service_url(self.config), "")

    def test_bad_service_urls_are_rejected_without_echoing_the_value(self):
        invalid = [
            "http://sample.invalid/", "https:///missing-host", "javascript:unexpected",
            "https://" + "sample" + "@" + "host.invalid/", "https://sample.invalid\\path",
            "https://sample.invalid/\nmore", "https://sample.invalid:99999/",
            "https://sample.invalid/?key=private", "https://sample.invalid/#private",
        ]
        for value in invalid:
            with self.subTest(value=value):
                os.environ[SERVICE_KEY] = value
                with self.assertRaises(ValueError) as error:
                    server.load_code_whitening_service_url(self.config)
                self.assertNotIn(value, str(error.exception))
                self.assertNotIn("private", str(error.exception))


class RevealArchive(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="builds with spaces ")))
        for module in (server, packer):
            self.enterContext(patch.multiple(module, OUT=self.out, APP_NAMES=("ExampleApp",)))
        self.enterContext(patch.object(server, SERVICE_KEY, SERVICE_URL))
        self.run = self.enterContext(patch("server.subprocess.run"))
        self.handler = object.__new__(server.Handler)
        self.handler.headers = {"Host": "127.0.0.1:8791", "Origin": "http://127.0.0.1:8791",
                                "X-RepoPack": server.TOKEN, "Sec-Fetch-Site": "same-origin"}
        self.handler.reply = Mock()
        self.code = dict(kind="code", name="Sample #1.rar", size=3)
        self.modules = dict(kind="modules", name="Windows modules.rar", size=3)
        self.owner = self.job(1, [self.code])
        self.file = self.out / self.owner / self.code["name"]
        self.file.write_bytes(b"rar")
        self.handler.path = f"/api/reveal/{self.owner}/code"

    def job(self, n, entries, **fields):
        job_id = f"20261219-010203-{n:010x}"
        folder = self.out / job_id
        folder.mkdir()
        job = dict(id=job_id, status="ready", repo=packer.APP_NAMES[0], files=entries)
        (folder / "job.json").write_text(json.dumps({**job, **fields}))
        return job_id

    def test_local_post_selects_escaped_file_and_returns_service_url_without_paths(self):
        self.handler.do_POST()
        self.handler.reply.assert_called_once_with({"opened": True, "codeWhiteningServiceUrl": SERVICE_URL})
        self.run.assert_called_once()
        args = self.run.call_args.args[0]
        self.assertEqual(args[-5:], ["ShowItems", "ass", "1", self.file.as_uri(), ""])
        self.assertIn("%20%231.rar", args[-2])

    def test_no_service_keeps_downloads_and_disables_reveal(self):
        self.handler.send_headers = Mock()
        self.handler.send_header = Mock()
        self.handler.end_headers = Mock()
        self.handler.wfile = io.BytesIO()
        with patch.object(server, SERVICE_KEY, ""):
            self.handler.do_POST()
            self.assertEqual(self.handler.reply.call_args.args[1], 404)
            self.handler.path = f"/download/{self.owner}/code"
            self.handler.do_GET()
        self.handler.send_headers.assert_called_once_with(200, "application/vnd.rar", 3)
        self.assertEqual(self.handler.wfile.getvalue(), b"rar")
        self.run.assert_not_called()

    def test_dashboard_state_does_not_expose_destination(self):
        self.handler.path = "/api/state"
        with patch.object(server, "applications", return_value=[]), \
             patch.object(server, "activity", return_value={}), \
             patch.object(server, "timer_active", return_value=False), \
             patch.dict(server.phone_menu.SYSTEMS, {}, clear=True):
            for value in ("", SERVICE_URL):
                with patch.object(server, SERVICE_KEY, value):
                    self.handler.do_GET()
                state = self.handler.reply.call_args.args[0]
                self.assertIs(state["codeWhiteningServiceEnabled"], bool(value))
                self.assertNotIn(SERVICE_URL, json.dumps(state))

    def test_unchanged_build_locates_separate_original_archives(self):
        older = self.job(2, [self.modules])
        modules = self.out / older / self.modules["name"]
        modules.write_bytes(b"rar")
        latest = self.job(3, [self.code, self.modules], status="unchanged",
                          reused=self.owner, moduleBuild=older)
        for kind, file in [("code", self.file), ("modules", modules)]:
            self.handler.path = f"/api/reveal/{latest}/{kind}"
            self.handler.do_POST()
            self.assertEqual(self.run.call_args.args[0][-2], file.as_uri())

    def test_missing_truncated_or_symlinked_archives_never_launch(self):
        self.file.write_bytes(b"x")
        self.handler.do_POST()
        self.file.unlink()
        self.handler.do_POST()
        other = self.out / "unrelated.rar"
        other.write_bytes(b"rar")
        self.file.symlink_to(other)
        self.handler.do_POST()
        self.assertEqual([call.args[1] for call in self.handler.reply.call_args_list], [404]*3)
        self.run.assert_not_called()

    def test_local_only_and_no_get_downloads(self):
        self.handler.do_GET()
        self.handler.path = f"/download/{self.owner}/code"
        self.handler.do_GET()
        for path in [f"{self.owner}/modules", f"{self.owner}/other", "../code", f"{self.owner}/code?file=x"]:
            self.handler.path = f"/api/reveal/{path}"
            self.handler.do_POST()
        self.handler.path = f"/api/reveal/{self.owner}/code"
        for key in ["Origin", "Host", "X-RepoPack", "Sec-Fetch-Site"]:
            with patch.dict(self.handler.headers, {key: "invalid"}):
                self.handler.do_POST()
        self.run.assert_not_called()
        self.assertEqual([call.args[1] for call in self.handler.reply.call_args_list], [404]*6 + [403]*4)
        self.assertNotIn(SERVICE_URL, str(self.handler.reply.call_args_list))

    def test_fallback_opens_folder_only_and_failure_is_reported(self):
        self.run.side_effect = [subprocess.TimeoutExpired("busctl", 4), None]
        self.handler.do_POST()
        self.assertEqual(self.run.call_args.args[0][-1], self.file.parent)
        self.handler.reply.assert_called_once_with({"opened": True, "codeWhiteningServiceUrl": SERVICE_URL})
        self.run.side_effect = FileNotFoundError()
        self.handler.do_POST()
        self.assertEqual(self.handler.reply.call_args.args[1], 503)
        self.assertNotIn(SERVICE_URL, str(self.handler.reply.call_args))
