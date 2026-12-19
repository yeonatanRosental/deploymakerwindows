import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import packer
import package_checks
import server
import typescript_fixes
from runtime import Windows


class WorkspaceTest(unittest.TestCase):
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
        self.enterContext(patch.dict(package_checks.BRANCHES, {}, clear=True))


class Tests(WorkspaceTest):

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
                 patch.object(packer, "manifests", return_value={}), \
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
                 patch.object(packer, "manifests", return_value={}), \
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


class PackageChecks(WorkspaceTest):
    def test_daily_repos_check_before_waiting_for_build_slots(self):
        repos = [packer.REPOS / name for name in ("ExampleApp", "SecondApp", "ThirdApp")]
        started = threading.Barrier(len(repos), timeout=5)
        built = []

        def compare(repo, commit):
            started.wait()
            return dict(status="match", mainBranch=package_checks.main_branch(repo.name))

        def package(job, branch, commit):
            built.append(job.repo)

        with patch.object(packer, "applications", return_value=repos), \
             patch.object(packer, "fetch", return_value=("dev", "a"*40)), \
             patch.object(packer, "check_packages", side_effect=compare), \
             patch.object(packer.Job, "_package", package), \
             patch.object(sys, "argv", ["pack", "--all", "--daily", "--jobs", "1"]):
            main = runpy.run_path(str(Path(__file__).with_name("pack")))["main"]
            self.assertEqual(main(), 0)
            self.assertCountEqual(built, repos)

    def test_compare_sections_in_both_directions(self):
        main = {"package.json": {"dependencies": {"same": "1", "a": "2"}, "scripts": {"build": "old"}},
                "Backend/package.json": {"devDependencies": {"b": "^1"}},
                "tools/package.json": {"overrides": {"foo": {"bar": "^2"}}}}
        dev = {"package.json": {"dependencies": {"a": "3", "same": "1"}, "scripts": {"build": "new"}},
               "shared/package.json": {"optionalDependencies": {"c": "*"}},
               "tools/package.json": {"overrides": {"foo": {"bar": "^2"}}}}
        changes = package_checks.differences(main, dev)
        self.assertEqual([(c["name"], c["main"], c["dev"]) for c in changes],
                         [("b", "^1", None), ("a", "2", "3"), ("c", None, "*")])
        self.assertEqual(changes[0]["section"], "devDependencies")
        self.assertEqual(changes[2]["file"], "shared/package.json")
        self.assertFalse(package_checks.differences({"package.json": {"version": "1"}},
                                                   {"package.json": {"version": "2"}}))

    def test_manifest_scan_uses_only_tracked_files_and_skips_e2e_before_parsing(self):
        repo = packer.REPOS / "fixture"
        repo.mkdir()
        packer.git(repo, "init", "-q")
        for directory in (".", "Backend", "E2E", "extra tools", "tools-e2e", "dist", "Frontend/node_modules/a"):
            (repo / directory).mkdir(exist_ok=True, parents=True)
            (repo / directory / "package.json").write_text('{"dependencies":{"x":"1"}}')
        for directory in ("Frontend/e2e/fixtures", "tests/E2e"):
            (repo / directory).mkdir(parents=True)
            (repo / directory / "package.json").write_text("must be skipped before parsing")
        (repo / "package-lock.json").write_text("ignore")
        packer.git(repo, "add", "-f", ".")
        packer.git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.org",
                   "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        oid = packer.git(repo, "rev-parse", "HEAD").decode().strip()
        (repo / "Backend/package.json").write_text("uncommitted")
        snapshot = packer.manifests(repo, oid)
        self.assertEqual(set(snapshot), {"package.json", "Backend/package.json", "tools-e2e/package.json",
                                         "extra tools/package.json"})
        self.assertEqual(snapshot["Backend/package.json"]["dependencies"]["x"], "1")
        self.assertFalse(packer.excluded(Path("E2E/package.json")))

    def test_only_the_configured_repo_uses_a_custom_branch(self):
        package_checks.BRANCHES["ExampleApp"] = "release"
        with patch.object(packer, "manifests", return_value={}):
            for name, branch in (("ExampleApp", "release"), ("SecondApp", "main")):
                repo = packer.REPOS / name
                with self.subTest(repo=name), patch.object(packer, "fetch", return_value=(branch, "b"*40)) as fetch:
                    report = packer.check_packages(repo, "a"*40)
                    fetch.assert_called_once_with(repo, branch)
                    self.assertEqual(report["mainBranch"], branch)
                    self.assertEqual(report["status"], "match")
                    self.assertIn(branch, package_checks.summary(report))

    def test_comparison_branch_configuration_requires_a_branch_name(self):
        path = packer.HOME / "branches.json"
        self.assertEqual(package_checks.load_branches(path), {})
        path.write_text('{"ExampleApp": "release/stable"}')
        self.assertEqual(package_checks.load_branches(path), {"ExampleApp": "release/stable"})
        for invalid in ("", "-a", "main:wrong", "a..b", "some branch", None):
            with self.subTest(branch=invalid), self.assertRaises(ValueError):
                path.write_text(json.dumps({"ExampleApp": invalid}))
                package_checks.load_branches(path)

    def test_daily_compares_new_baseline_even_with_unchanged_dev_and_notifies_once(self):
        repo = packer.REPOS / "ExampleApp"
        dev = "a" * 40
        pair = dict(id="20260101-020000-abcdef0123", files=[], targets=[])
        package_checks.BRANCHES[repo.name] = "release"
        branches = {"release": "b"*40, "dev": dev}

        def fetch(repo, branch="dev"):
            return branch, branches[branch]

        def manifests(repo, ref):
            if ref == dev:
                return {"tools/package.json": {"devDependencies": {"tool": "1"}}}
            return {"package.json": {"dependencies": {"example": "https://example.org/placeholder"}}}

        with patch.object(packer, "fetch", side_effect=fetch), \
             patch.object(packer, "manifests", side_effect=manifests), \
             patch.object(packer, "reusable_build", return_value=pair), \
             patch.object(packer, "rar_program", side_effect=AssertionError("unexpected build")), \
             patch.object(subprocess, "run") as notify:
            for main in ["b"*40, "c"*40]:
                branches["release"] = main
                job = packer.Job(repo, trigger="daily")
                self.assertTrue(job.run())
                self.assertEqual(job.data["status"], "unchanged")
                self.assertEqual(job.data["mainBranch"], "release")
                self.assertIn("release", "\n".join(job.data["log"]))
                self.assertEqual(job.data["mainCommit"], main)
                self.assertEqual(job.data["packageChanges"], 2)
                self.assertEqual(job.data["reused"], pair["id"])
            notify.assert_called_once()
            self.assertEqual(notify.call_args.args[0][0], "notify-send")
            self.assertIn("release", " ".join(notify.call_args.args[0]))
            report = package_checks.read(packer.OUT, repo.name)
            self.assertEqual(report["mainBranch"], "release")
            self.assertEqual(report["extra"], ["package.json", "tools/package.json"])
            self.assertNotIn("placeholder", json.dumps(report))
            branches["release"] = dev
            self.assertEqual(packer.check_packages(repo)["status"], "match")
            self.assertEqual(package_checks.read(packer.OUT, repo.name)["changes"], [])
            notify.assert_called_once()

    def test_missing_custom_branch_skips_comparison_and_keeps_dev_available(self):
        repo = packer.REPOS / "ExampleApp"
        package_checks.BRANCHES[repo.name] = "release"
        with patch.object(packer, "fetch", side_effect=[("dev", "a"*40), RuntimeError("missing branch")]) as fetch, \
             patch.object(packer, "reusable_build", return_value=dict(id="previous", files=[])):
            job = packer.Job(repo, trigger="daily")
            self.assertTrue(job.run())
            self.assertEqual(fetch.call_count, 2)
            fetch.assert_called_with(repo, "release")
            self.assertEqual(job.data["status"], "unchanged")
            self.assertEqual(job.data["packageStatus"], "unavailable")
            report = package_checks.read(packer.OUT, repo.name)
            self.assertEqual(report["mainBranch"], "release")
            self.assertIn("release", report["reason"])


class TypeScriptExports(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.repo = packer.REPOS / "ExampleApp"
        self.config = packer.HOME / "typescript-fixes.json"
        self.rule = dict(file="src/sample.ts", find="const label = item;", replace="const label = String(item);")

    def rules(self, *rules):
        self.config.write_text(json.dumps({self.repo.name: rules}))
        return typescript_fixes.load(self.config, self.repo.name)

    def test_rules_are_optional_and_repo_specific(self):
        self.assertEqual(typescript_fixes.load(self.config, self.repo.name), [])
        self.assertEqual(typescript_fixes.revision([]), 0)
        rules = self.rules(self.rule)
        self.assertEqual(typescript_fixes.load(self.config, "AnotherApp"), [])
        self.assertEqual(typescript_fixes.revision(rules), typescript_fixes.revision([self.rule]))
        self.assertNotEqual(typescript_fixes.revision(rules), typescript_fixes.revision([]))

    def test_only_unambiguous_matches_are_changed_and_line_endings_survive(self):
        rules = self.rules(self.rule)
        code = packer.HOME / "staged"
        path = code / self.rule["file"]
        path.parent.mkdir(parents=True)
        self.assertEqual(typescript_fixes.apply_to_export(code, rules), [])
        old, new = self.rule["find"], self.rule["replace"]
        for unchanged in ("unrelated", old + old, old + new):
            path.write_text(unchanged)
            self.assertEqual(typescript_fixes.apply_to_export(code, rules), [])
            self.assertEqual(path.read_text(), unchanged)
        path.write_bytes((old + "\r\n").encode())
        self.assertEqual(typescript_fixes.apply_to_export(code, rules), [self.rule["file"]])
        self.assertEqual(path.read_bytes(), (new + "\r\n").encode())
        self.assertEqual(typescript_fixes.apply_to_export(code, rules), [])

    def test_reject_unsafe_rules_and_linked_files(self):
        for invalid in ("../sample.ts", "src/../app.ts", "/absolute.ts", r"D:\file.ts", "package.json", ".env"):
            with self.subTest(path=invalid), self.assertRaises(ValueError):
                self.rules(dict(self.rule, file=invalid))
        for invalid in (dict(self.rule, find=""), dict(self.rule, replace=1), {}):
            with self.assertRaises(ValueError):
                self.rules(invalid)
        code = packer.HOME / "staged"
        code.mkdir()
        (self.repo / "sample.ts").write_text(self.rule["find"])
        (code / "src").symlink_to(self.repo)
        with self.assertRaises(ValueError):
            typescript_fixes.apply_to_export(code, self.rules(self.rule))
        self.assertEqual((self.repo / "sample.ts").read_text(), self.rule["find"])

    def test_new_rules_repack_only_the_source_once(self):
        commit = "a"*40
        old = packer.OUT / "20260101-020000-abcdef0123"
        old.mkdir(parents=True)
        files = [dict(kind=k, name=k+".rar", size=3) for k in ("code", "modules")]
        for entry in files:
            (old / entry["name"]).write_bytes(b"rar")
        job = dict(id=old.name, repo=self.repo.name, branch="dev", source="latest", mode="both",
                   status="ready", commit=commit, files=files,
                   dependencyKey=packer.dependency_key(["."], lambda target: "{}"))
        (old / "job.json").write_text(json.dumps(job))
        self.assertIsNotNone(packer.reusable_build(self.repo.name, commit))
        self.rules(self.rule)
        self.assertIsNone(packer.reusable_build(self.repo.name, commit))

        def export(repo, oid, code):
            (code / "src").mkdir(parents=True)
            (code / "package.json").write_text("{}")
            (code / self.rule["file"]).write_text(self.rule["find"])

        def compress(rar, folder, roots, output, *, code):
            self.assertTrue(code)
            self.assertEqual((folder / roots[0] / self.rule["file"]).read_text(), self.rule["replace"])
            output.write_bytes(b"fixed")

        with patch.object(packer, "fetch", return_value=("dev", commit)), \
             patch.object(packer, "manifests", return_value={}), \
             patch.object(packer, "export_commit", side_effect=export) as stage, \
             patch.object(packer, "archive", side_effect=compress), \
             patch.object(packer, "rar_program", return_value="fake"), \
             patch.object(packer, "Windows", side_effect=AssertionError("unexpected npm")):
            fresh = packer.Job(self.repo, trigger="daily")
            self.assertTrue(fresh.run())
            self.assertEqual(fresh.data["typescriptFix"], self.rule["file"])
            self.assertTrue(fresh.data["files"][0]["name"].endswith("-ts-fixed-code.rar"))
            self.assertEqual(fresh.data["moduleBuild"], old.name)
            again = packer.Job(self.repo, trigger="daily")
            self.assertTrue(again.run())
            self.assertEqual(again.data["status"], "unchanged")
            self.assertEqual(again.data["typescriptFix"], fresh.data["typescriptFix"])
            self.assertEqual(again.data["reused"], fresh.id)
            self.assertEqual(packer.archive_path(again.data, files[1]), old / "modules.rar")
            stage.assert_called_once()


if __name__ == "__main__":
    unittest.main()
