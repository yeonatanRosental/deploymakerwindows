import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

import packer
import server
from runtime import Windows


class Tests(unittest.TestCase):
    def setUp(self):
        # Every build runs against a synthetic checkout and an isolated output tree.
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        (root / "ExampleApp/.git").mkdir(parents=True)
        home = root / "packager"
        home.mkdir()
        self.enterContext(patch.multiple(packer, HOME=home, REPOS=root, APP_NAMES=("ExampleApp",),
                                         OUT=home / "out"))

    def test_private_and_generated_files(self):
        for path in (".env", "Frontend/.env.local", "Backend/.npmrc", ".git/config", "dist/f",
                     "a/secret.pem", "node_modules/xyz.js", "a/old.RAR", "a/__pycache__/b.pyc"):
            self.assertTrue(packer.excluded(Path(path)), path)
        for path in (".env.example", "Backend/.env.dev.example", "src/index.ts", "package-lock.json"):
            self.assertFalse(packer.excluded(Path(path)), path)

    def test_https_only(self):
        with patch.object(packer, "git", return_value=b"git@github.com:sample/Example.git\n"):
            self.assertEqual(packer.remote("."), "https://github.com/sample/Example.git")
        origin = b"https://" + b"test-user:placeholder" + b"@example.org/team/a.git"
        with patch.object(packer, "git", return_value=origin):
            self.assertEqual(packer.remote("."), "https://example.org/team/a.git")

    def test_only_requested_apps(self):
        selected = packer.HOME / "repos.json"
        self.assertEqual(packer.configured_repos(selected), ())
        selected.write_text('["ExampleApp", "SecondApp", "ExampleApp"]')
        self.assertEqual(packer.configured_repos(selected), ("ExampleApp", "SecondApp"))
        for invalid in ["ExampleApp", [""], [".."], ["../other"], ["/app"], ["-x"],
                        ["@file"], [None], ["A/B"], ["App."], ["a\\b"]]:
            selected.write_text(json.dumps(invalid))
            with self.assertRaises(ValueError):
                packer.configured_repos(selected)
        (packer.REPOS / "other-repo/.git").mkdir(parents=True)
        self.assertEqual(packer.applications(), [packer.REPOS / "ExampleApp"])
        with self.assertRaisesRegex(ValueError, "outside"):
            packer.Job(packer.REPOS / "other-repo")

    def test_ignores_symlinks_and_the_packager(self):
        (packer.HOME / ".git").mkdir()
        (packer.REPOS / "Link").symlink_to(packer.REPOS / "ExampleApp")
        with patch.object(packer, "APP_NAMES", ("Link", packer.HOME.name)):
            self.assertEqual(packer.applications(), [])

    def test_install_counts_are_asynchronous_and_shared_by_tabs(self):
        job = dict(id="id", repo="ExampleApp", staging="pack-a", status="running",
                   log=["Frontend · npm install --include=dev"])
        started, release = threading.Event(), threading.Event()
        walk = server.os.walk

        def slow_walk(path):
            started.set()
            if not release.wait(timeout=2):
                raise TimeoutError("Dashboard waited on file counts")
            return walk(path)

        with tempfile.TemporaryDirectory() as tmp, patch.object(server, "DRIVE", Path(tmp)), \
             patch.object(server, "history", side_effect=lambda: [job.copy()]), \
             patch.object(server, "SCAN", None), patch.object(server, "COUNTS", {}), \
             patch.object(server, "time") as clock:
            clock.monotonic.return_value = 100
            path = Path(tmp) / "pack-a/ExampleApp/Frontend/node_modules/pkg"
            path.mkdir(parents=True)
            (path / "a.js").touch()
            with patch.object(server.os, "walk", side_effect=slow_walk):
                try:
                    self.assertNotIn("installedFiles", server.dashboard_jobs()[0])
                    scan = server.SCAN
                    self.assertTrue(started.wait(timeout=2))
                    self.assertNotIn("installedFiles", server.dashboard_jobs()[0])
                    self.assertIs(scan, server.SCAN)
                finally:
                    release.set()
                scan.result(timeout=2)
            self.assertEqual(server.dashboard_jobs()[0]["installedFiles"], 1)
            self.assertIs(scan, server.SCAN)
            (path / "b.js").touch()
            clock.monotonic.return_value += server.COUNT_INTERVAL
            self.assertEqual(server.dashboard_jobs()[0]["installedFiles"], 1)
            server.SCAN.result(timeout=2)
            self.assertEqual(server.dashboard_jobs()[0]["installedFiles"], 2)
            job["log"].append("Frontend · npm ci --include=dev")
            self.assertNotIn("installedFiles", server.dashboard_jobs()[0])
            server.SCAN.result(timeout=2)
            job["status"] = "ready"
            self.assertNotIn("installedFiles", server.dashboard_jobs()[0])
            self.assertFalse(server.COUNTS)

    def test_failed_fetch_never_builds_local_head(self):
        with patch.object(packer, "remote", return_value="https://example.org/team/sample.git"), \
             patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaisesRegex(RuntimeError, "HTTPS fetch failed"):
                packer.fetch(".")

    def test_export_is_pinned(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "src"
            repo.mkdir()
            def git(*args):
                return packer.git(repo, *args).decode().strip()
            git("init", "-q")
            (repo / "a.txt").write_text("original")
            (repo / ".env").write_text("private")
            git("add", ".")
            git("-c", "user.name=Test", "-c", "user.email=test@example.org",
                "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
            oid = git("rev-parse", "HEAD")
            (repo / "a.txt").write_text("local edit")
            out = Path(tmp) / "out"
            packer.export_commit(repo, oid, out)
            self.assertEqual((out / "a.txt").read_text(), "original")
            self.assertFalse((out / ".env").exists())
            self.assertEqual((repo / "a.txt").read_text(), "local edit")

    def test_order_and_development_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            for folder in ["sharedFiles", "Backend", "Frontend"]:
                (path / folder).mkdir()
                (path / folder / "package.json").write_text("{}")
            self.assertEqual(packer.components(path), ["sharedFiles", "Backend", "Frontend"])
            p = path / "Backend" / "package.json"
            contents = json.dumps({"scripts": {"prepare": "sh ../.githooks/install.sh"}})
            p.write_text(contents)
            windows = Windows.__new__(Windows)
            windows.offline = False
            windows.progress = lambda line: None
            calls = []
            def record(cwd, npm, command, *flags):
                self.assertNotIn("prepare", json.loads(p.read_text())["scripts"])
                self.assertIn("--include=dev", flags)
                self.assertIn("--install-links", flags)
                calls.append(command)
            windows.run = record
            windows.check = lambda folder: None
            windows.install(p.parent)
            self.assertEqual(calls, ["install", "ci"])
            self.assertEqual(p.read_text(), contents)

    def test_daily_skip_requires_last_good_pair(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(packer, "OUT", Path(tmp)):
            repo = packer.REPOS / "ExampleApp"
            old = Path(tmp) / "20260101-020000-abcdef0123"
            old.mkdir()
            files = [dict(kind=k, name=k + ".rar", size=3) for k in ("code", "modules")]
            job = dict(id=old.name, repo="ExampleApp", branch="dev", source="latest", mode="both",
                       status="ready", commit="a"*40, files=files)
            for file in files:
                (old / file["name"]).write_bytes(b"rar")
            meta = old / "job.json"
            meta.write_text(json.dumps(job))
            self.assertIsNone(packer.reusable_build("ExampleApp", "b"*40))
            self.assertIsNone(packer.reusable_build("SecondApp", "a"*40))
            with patch.object(packer, "fetch", return_value=("dev", "a"*40)), \
                 patch.object(packer, "rar_program", side_effect=RuntimeError("builder reached")):
                build = packer.Job(repo, trigger="daily")
                self.assertTrue(build.run())
                self.assertEqual(build.data["status"], "unchanged")
                self.assertEqual(build.data["reused"], old.name)
                self.assertEqual(list(build.directory.glob("*.rar")), [])
                with self.assertRaisesRegex(RuntimeError, "builder reached"):
                    packer.Job(repo, trigger="web")._build()
            for field, value in (("status", "failed"), ("source", "local"), ("mode", "code")):
                meta.write_text(json.dumps({**job, field: value}))
                self.assertIsNone(packer.reusable_build("ExampleApp", "a"*40))
            meta.write_text(json.dumps(job))
            (old / "modules.rar").write_bytes(b"x")
            self.assertIsNone(packer.reusable_build("ExampleApp", "a"*40))
            (old / "modules.rar").unlink()
            self.assertIsNone(packer.reusable_build("ExampleApp", "a"*40))

    def test_manifest_key_only_changes_for_dependency_inputs(self):
        def key(**package):
            return packer.dependency_key(["Backend"], lambda target: json.dumps(package))
        base = key(dependencies={"b": "2", "a": "1"}, scripts={"build": "old"})
        self.assertEqual(base, key(dependencies={"a": "1", "b": "2"}, scripts={"build": "new"}))
        self.assertNotEqual(base, key(dependencies={"a": "1"}))
        self.assertNotEqual(base, key(dependencies={"a": "1", "b": "3"}))
        self.assertNotEqual(base, key(dependencies={"a": "1", "b": "2"}, devDependencies={"c": "1"}))

    def test_new_commit_uses_previous_modules_and_new_code(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(packer, "OUT", Path(tmp)):
            repo = packer.REPOS / "ExampleApp"
            old = Path(tmp) / "20260101-020000-abcdef0123"
            old.mkdir()
            old_file = dict(kind="modules", name="modules.rar", size=3)
            job = dict(id=old.name, repo="ExampleApp", branch="dev", source="latest", mode="both",
                       status="ready", commit="a"*40, files=[old_file],
                       dependencyKey=packer.dependency_key(["Frontend"], lambda target: "{}"))
            (old / "modules.rar").write_bytes(b"rar")
            (old / "job.json").write_text(json.dumps(job))
            def export(repo, commit, code):
                (code / "Frontend").mkdir(parents=True)
                (code / "Frontend/package.json").write_text('{"description":"new code"}')
            def compress(rar, folder, roots, output, *, code):
                self.assertTrue(code)
                output.write_bytes(b"new code")
            with patch.object(packer, "fetch", return_value=("dev", "b"*40)), \
                 patch.object(packer, "export_commit", side_effect=export), \
                 patch.object(packer, "archive", side_effect=compress), \
                 patch.object(packer, "rar_program", return_value="fake"), \
                 patch.object(packer, "Windows", side_effect=AssertionError("unexpected npm")):
                build = packer.Job(repo, trigger="daily")
                self.assertTrue(build.run())
                self.assertEqual(build.data["moduleBuild"], old.name)
                self.assertEqual(packer.archive_path(build.data, old_file), old / "modules.rar")
                self.assertEqual(len(list(build.directory.glob("*.rar"))), 1)
                self.assertIsNotNone(packer.reusable_build(repo.name, "b"*40))
                again = packer.Job(repo, trigger="daily")
                self.assertTrue(again.run())
                self.assertEqual(again.data["status"], "unchanged")
                self.assertEqual(packer.archive_path(again.data, old_file), old / "modules.rar")
                (old / "modules.rar").unlink()
                self.assertIsNone(packer.reusable_modules(repo, "latest", job["dependencyKey"]))

    def test_windows_path_collisions(self):
        seen = set()
        packer.valid_path(Path("src/Example.ts"), seen)
        with self.assertRaises(ValueError):
            packer.valid_path(Path("src/example.ts"), seen)
        with self.assertRaises(ValueError):
            packer.valid_path(Path("node_modules/a?"), seen)


if __name__ == "__main__":
    unittest.main()
