#!/usr/bin/env python3
"""Make separate source and Windows x64 node_modules RARs from local Git working trees."""
import re
import hashlib
import tarfile
import time
import uuid
import fcntl
from urllib.parse import urlsplit
import json
import os
import shutil
import subprocess
import tempfile
from contextlib import nullcontext
from pathlib import Path

import package_checks
import typescript_fixes
from runtime import DRIVE, HOME, Windows, rar_program

REPOS = HOME.parent


def configured_repos(path):
    """Return explicitly selected sibling directory names. Never discover checkouts."""
    if not path.exists():
        return ()
    names = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(names, list) or any(
            not isinstance(name, str) or not re.fullmatch(r"[\w][\w. -]*", name)
            or name.endswith((" ", ".")) for name in names):
        raise ValueError("repos.json must be an array of simple folder names, such as [\"ExampleApp\"]")
    return tuple(dict.fromkeys(names))


APP_NAMES = configured_repos(HOME / "repos.json")
EXCLUDE = {".git", ".svn", ".idea", ".vscode", "node_modules", "dist", "build", "coverage",
           "__pycache__", ".next", ".cache", ".turbo", "outputs", "project characterization",
           ".npmrc", ".yarnrc", ".yarnrc.yml", ".ds_store", ".aws", ".ssh"}
SKIP_SUFFIX = {".rar", ".zip", ".7z", ".tar", ".tgz", ".gz", ".log", ".pyc", ".tsbuildinfo",
               ".pfx", ".p12", ".pem", ".key", ".db", ".sqlite", ".bak"}


def components(repo):
    dirs = {p.name.lower(): p.name for p in repo.iterdir() if p.is_dir() and not p.is_symlink()
            and (p / "package.json").is_file()}
    root = repo / "package.json"
    return package_targets(dirs, json.loads(root.read_bytes()) if root.is_file() else None)


def package_targets(dirs, pkg):
    targets = [dirs[k] for k in ("sharedfiles", "shared", "backend", "frontend") if k in dirs]
    if pkg is not None:
        if pkg.get("workspaces"):
            return ["."]
        if not targets or pkg.get("dependencies") or pkg.get("devDependencies"):
            targets.append(".")
    return targets


def remote(repo):
    url = git(repo, "remote", "get-url", "origin").decode().strip()
    if url.startswith("git@"):
        url = "https://" + url[4:].replace(":", "/", 1)
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "ssh") or not parsed.hostname:
        raise ValueError("Set an HTTPS origin on this repository")
    return "https://" + parsed.hostname + parsed.path


def applications():
    return [REPOS / name for name in APP_NAMES
            if REPOS / name != HOME and not (REPOS / name).is_symlink()
            and (REPOS / name / ".git").exists()]


def fetch(repo, branch="dev", *, timeout=None):
    url = remote(repo)
    # Let Git use the signed-in user's credential helper. Never prompt a background job.
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    git_options = ["-c", "core.hooksPath=/dev/null"]
    if urlsplit(url).hostname == "github.com":
        helper = Path(git(repo, "--exec-path").decode().strip()) / "git-credential-libsecret"
        if os.access(helper, os.X_OK) or shutil.which("git-credential-libsecret"):
            git_options += ["-c", "credential.https://github.com.helper=libsecret"]

    def network(*args):
        proc = subprocess.run(["git", "-C", repo, *git_options, *args],
                              env=env, capture_output=True, text=True,
                              timeout=timeout or (180 if branch == "dev" else 45))
        if proc.returncode:
            raise RuntimeError("HTTPS fetch failed. Check your Git credentials and network. "
                               "No cached build was substituted.")
        return proc.stdout
    dest = "refs/remotes/origin/" + branch
    network("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
            url, "refs/heads/" + branch + ":" + dest)
    return branch, git(repo, "rev-parse", "--verify", dest + "^{commit}").decode().strip()


def export_commit(repo, commit, destination):
    with tempfile.TemporaryFile() as buf:
        subprocess.run(["git", "-C", repo, "archive", "--format=tar", commit], stdout=buf, check=True)
        buf.seek(0)
        with tarfile.open(fileobj=buf) as archive:
            seen = set()
            for entry in archive:
                rel = Path(entry.name)
                if excluded(rel) or entry.isdir():
                    continue
                if not entry.isfile() or ".." in rel.parts or rel.is_absolute():
                    raise ValueError(f"Unsupported Git path: {rel}")
                valid_path(rel, seen)
                target = destination / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("wb") as f:
                    shutil.copyfileobj(archive.extractfile(entry), f)


def valid_path(rel, seen):
    if str(rel).casefold() in seen or any(c in str(rel) for c in '\\:*?"<>|\r\n'):
        raise ValueError(f"Invalid or duplicate Windows path {rel}")
    seen.add(str(rel).casefold())


def excluded(path):
    for part in path.parts:
        name = part.lower()
        if name in EXCLUDE or (name.startswith(".env") and not name.endswith((".example", ".sample", ".template"))):
            return True
    return path.suffix.lower() in SKIP_SUFFIX


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def manifests(repo, commit):
    packages = {}
    for entry in git(repo, "ls-tree", "-rz", commit).split(b"\0"):
        if not entry:
            continue
        info, path = entry.split(b"\t", 1)
        if path.split(b"/")[-1] != b"package.json":
            continue
        path = path.decode("utf-8")
        if excluded(Path(path)) or "e2e" in path.casefold().split("/")[:-1]:
            continue
        mode, _, oid = info.split()
        if mode not in (b"100644", b"100755"):
            raise ValueError("Unsupported package.json file type")
        packages[path] = json.loads(git(repo, "cat-file", "blob", oid.decode()))
    return packages


def compare_packages(repo, dev=None, *, fetcher=None):
    """Compare pinned snapshots without creating builds, saving state or sending alerts."""
    fetcher = fetcher or fetch
    reason = "Could not fetch dev over HTTPS."
    try:
        if dev is None:
            _, dev = fetcher(repo)
        branch = package_checks.main_branch(repo.name)
        reason = f"Could not fetch {branch} over HTTPS."
        _, main = fetcher(repo, branch)
        reason = "Could not read all package.json files."
        before, after = manifests(repo, main), manifests(repo, dev)
        changes = package_checks.differences(before, after)
        dirs = {Path(f).parent.name.lower(): Path(f).parent.name for f in after if len(Path(f).parts) == 2}
        targets = package_targets(dirs, after.get("package.json"))
        installed = {str(Path(directory) / "package.json") for directory in targets}
        report = dict(status="different" if changes else "match", main=main, dev=dev, changes=changes,
                      extra=sorted({item["file"] for item in changes} - installed))
    except (OSError, RuntimeError, ValueError, TypeError, subprocess.SubprocessError):
        report = dict(status="unavailable", reason=reason)
    return report


def check_packages(repo, dev=None):
    """Save the dashboard comparison and notify on newly detected differences."""
    return package_checks.save(OUT, repo.name, compare_packages(repo, dev))


def snapshot(repo, destination, targets):
    names = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    files = {Path(os.fsdecode(f)) for f in names.split(b"\0") if f}
    # Some apps deliberately ignore package-lock.json. It still belongs to the install input.
    for target in targets:
        files.add(Path(target) / "package-lock.json")
    seen = set()
    for rel in sorted(files):
        source = repo / rel
        if excluded(rel) or not source.exists():
            continue
        if source.is_symlink() or not source.is_file() or source.resolve() != source:
            raise ValueError(f"Cannot safely copy {rel} into a Windows archive")
        valid_path(rel, seen)
        out = destination / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, out)
    for target in targets:
        if not (destination / target / "package.json").is_file():
            raise ValueError(f"No exportable package.json in {target}")


def archive(rar, folder, roots, output, *, code=False):
    # Only pass the selected roots to RAR and require every staged file to round-trip.
    expected = set()
    for root in roots:
        if not (folder / root).is_dir():
            raise ValueError(f"Missing archive input {root}")
        for f in (folder / root).rglob("*"):
            if any(c in f.name for c in '\\:*?"<>|\r\n'):
                raise ValueError(f"Non-portable file name {f.relative_to(folder)}")
            if f.is_symlink():
                raise ValueError(f"Non-portable link {f.relative_to(folder)}")
            if f.is_file():
                expected.add(str(f.relative_to(folder)))
    if not expected:
        raise ValueError("No files to archive")
    print(f"  {output.name}   {len(expected):,} files", flush=True)
    subprocess.run([rar, "a", "-cfg-", "-idq", "-m1", "-s", "-mt4", output, *roots],
                   cwd=folder, check=True)
    subprocess.run([rar, "t", "-cfg-", "-idq", output], check=True)
    entries = subprocess.check_output([rar, "lb", "-cfg-", output], text=True).splitlines()
    if code and any(excluded(Path(entry)) for entry in entries):
        raise ValueError("Disallowed path in the code RAR")
    actual = {e for e in entries if not (folder / e).is_dir()}
    if actual != expected:
        raise ValueError(f"RAR file list mismatch: {sorted(actual ^ expected)[:4]}")
    print(f"  Verified {output.stat().st_size / 1048576:.1f} MiB", flush=True)


OUT = HOME / "out"


# Compare only the inputs that declare packages, versions and their installation rules.
# A repository version bump, description edit or reordered JSON has no effect.
DEPENDENCY_KEYS = (
    "dependencies", "devDependencies", "optionalDependencies", "peerDependencies",
    "peerDependenciesMeta", "overrides", "bundledDependencies", "bundleDependencies",
    "workspaces", "os", "cpu",
)


def dependency_key(targets, load):
    declarations = {}
    for target in targets:
        package = json.loads(load(target))
        declarations[target] = {key: package[key] for key in DEPENDENCY_KEYS if package.get(key)}
    canonical = json.dumps(declarations, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def archive_path(job, entry):
    owner = job.get("reused", job["id"])
    if entry["kind"] == "modules" and job.get("moduleBuild"):
        owner = job["moduleBuild"]
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{10}", owner):
        raise ValueError("Bad archive reference")
    path = OUT / owner / entry["name"]
    if (path.parent != OUT / owner or path.parent.is_symlink() or path.suffix != ".rar"
            or path.is_symlink() or not path.is_file() or not entry["size"]
            or path.stat().st_size != entry["size"]):
        raise ValueError("Missing or incomplete RAR")
    if owner != job["id"]:
        original = json.loads((path.parent / "job.json").read_bytes())
        if (original["repo"] != job["repo"] or original["status"] != "ready"
                or entry not in original["files"]):
            raise ValueError("Archive belongs to a different build")
    return path


def reusable_modules(repo, source, key):
    for meta in sorted(OUT.glob("*/job.json"), reverse=True):
        try:
            old = json.loads(meta.read_bytes())
            if (old.get("repo") != repo.name or old.get("status") != "ready" or old.get("moduleBuild")
                    or (source == "latest" and old.get("source") != "latest") or old.get("id") != meta.parent.name):
                continue
            entry = next((f for f in old["files"] if f["kind"] == "modules"), None)
            if not entry:
                continue
            old_key = old.get("dependencyKey")
            if not old_key and old.get("source") == "latest" and old.get("targets"):
                # First-generation archives predate this index. Use the exact Git snapshot.
                def from_commit(target):
                    rel = Path(target) / "package.json"
                    return git(repo, "show", old["commit"] + ":" + rel.as_posix())
                old_key = dependency_key(old["targets"], from_commit)
            if key != old_key:
                continue
            archive_path(old, entry)
            return old, entry
        except (OSError, ValueError, TypeError, KeyError, subprocess.CalledProcessError):
            continue
    return None


def reusable_build(repo, commit, rules=None):
    """Return only the last successful remote dev pair if both files still exist."""
    if rules is None:
        rules = typescript_fixes.load(HOME / "typescript-fixes.json", repo)
    revision = typescript_fixes.revision(rules)
    for folder in sorted(OUT.glob("*/job.json"), reverse=True):
        try:
            job = json.loads(folder.read_bytes())
            if (job.get("repo") != repo or job.get("branch") != "dev" or job.get("source") != "latest"
                    or job.get("mode") != "both" or job.get("status") != "ready"):
                continue
            if (job.get("commit") != commit or job["id"] != folder.parent.name
                    or job.get("typescriptRevision", 0) != revision
                    or folder.parent.is_symlink() or len(job["files"]) != 2
                    or {f["kind"] for f in job["files"]} != {"code", "modules"}):
                return None
            for f in job["files"]:
                archive_path(job, f)
            return job
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return None


class Job:
    def __init__(self, repo, source="latest", mode="both", trigger="manual", offline=False):
        if repo not in applications():
            raise ValueError("Repository is outside the configured app list")
        self.repo = repo
        self.offline = offline
        self.id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:10]
        self.directory = OUT / self.id
        self.directory.mkdir(parents=True)
        self.data = dict(id=self.id, repo=str(repo.relative_to(REPOS)), source=source, mode=mode,
                         trigger=trigger, created=int(time.time()), pid=os.getpid(), status="queued", files=[], log=[])
        self.update("Queued")

    def update(self, message, **fields):
        print(f"[{self.repo.name}] {message}", flush=True)
        self.data.update(fields)
        self.data["log"].append(message)
        temp = self.directory / ".job.tmp"
        temp.write_text(json.dumps(self.data), encoding="utf8")
        temp.replace(self.directory / "job.json")

    def publish(self, rar, folder, roots, kind):
        suffix = "code" if kind == "code" else "node_modules-win-x64"
        if kind == "code" and self.data.get("typescriptFix"):
            suffix = "ts-fixed-code"
        name = f"{self.repo.name}-{self.data['branch'].replace('/', '-')}-{self.data['commit'][:8]}-{suffix}.rar"
        work = self.directory / ("." + name)
        self.update(f"Packing and testing {suffix}.rar")
        archive(rar, folder, roots, work, code=kind == "code")
        path = work.rename(self.directory / name)
        self.data["files"].append(dict(kind=kind, name=name, size=path.stat().st_size))
        self.update(f"Verified {name}")

    def run(self, slots=None):
        try:
            self._build(slots)
            if self.data["status"] != "unchanged":
                self.update("Complete", status="ready", ended=int(time.time()))
            return True
        except Exception as exc:
            reason = re.sub(r"https?://[^/\s]+@", "https://", str(exc))
            self.update(reason, status="failed", ended=int(time.time()))
            return False

    def _build(self, slots=None):
        repo = self.repo
        self.update("Fetching over HTTPS" if self.data["source"] == "latest" else "Reading checkout",
                    status="running", pid=os.getpid())
        if self.data["source"] == "latest":
            try:
                branch, commit = fetch(repo)
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                package_checks.save(OUT, repo.name, dict(status="unavailable", reason="Could not fetch dev over HTTPS."))
                raise
            report = check_packages(repo, commit)
            self.update(package_checks.summary(report), packageStatus=report["status"],
                        packageChanges=len(report.get("changes", [])), mainCommit=report.get("main"),
                        mainBranch=report["mainBranch"])
        else:
            branch = "local"
            commit = git(repo, "rev-parse", "HEAD").decode().strip()
        self.update(f"{branch} · {commit[:8]}", branch=branch, commit=commit)
        if self.data["mode"] != "modules":
            self.rules = typescript_fixes.load(HOME / "typescript-fixes.json", repo.name)
        if self.data["trigger"] == "daily" and self.data["mode"] == "both" and branch == "dev":
            previous = reusable_build(self.data["repo"], commit, self.rules)
            if previous:
                self.update("No changes on dev. Reusing the last verified RARs.", status="unchanged",
                            reused=previous["id"], files=previous["files"], ended=int(time.time()),
                            typescriptRevision=previous.get("typescriptRevision", 0),
                            typescriptFix=previous.get("typescriptFix"),
                            moduleBuild=previous.get("moduleBuild"), moduleCommit=previous.get("moduleCommit"),
                            targets=previous.get("targets", []))
                return
        with slots or nullcontext():
            self._package(branch, commit)

    def _package(self, branch, commit):
        repo = self.repo
        rar = rar_program()
        scratch = HOME / ".work"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            code = Path(tmp) / repo.name
            if branch == "local" and self.data["source"] == "local":
                snapshot(repo, code, components(repo))
            else:
                export_commit(repo, commit, code)
            targets = components(code)
            if self.data["mode"] != "modules":
                self.data["typescriptRevision"] = typescript_fixes.revision(self.rules)
                changed = typescript_fixes.apply_to_export(code, self.rules)
                if changed:
                    files = ", ".join(changed)
                    self.update(f"Applied TypeScript fixes to exported files: {files}", typescriptFix=files)
                self.publish(rar, code.parent, [repo.name], "code")
            if self.data["mode"] == "code":
                return
            if not targets:
                if self.data["mode"] == "modules":
                    raise ValueError("No npm package in this commit")
                self.update("No package.json, source only")
                return
            key = dependency_key(targets, lambda target: (code / target / "package.json").read_bytes())
            self.data.update(dependencyKey=key, targets=targets)
            match = reusable_modules(repo, self.data["source"], key)
            if match:
                old, entry = match
                self.data["files"].append(entry)
                self.update("Dependencies unchanged. Reusing Windows modules from " + old["commit"][:8],
                            moduleBuild=old["id"], moduleCommit=old["commit"], runtime=old.get("runtime"))
                if "sharedFiles" in targets and (branch == "local" or old["commit"] != commit):
                    self.update("If sharedFiles changed, run this from the extracted app folder in Windows Command Prompt.\n"
                                "npm run build:shared && node -e \"const fs=require('fs'),n=require('./sharedFiles/package.json').name;"
                                "for(const p of ['Backend','Frontend']){const d=p+'/node_modules/'+n;"
                                "if(fs.existsSync(d))fs.cpSync('sharedFiles/dist',d+'/dist',{recursive:true})}\"")
                return
            self.update("Checking Windows Node.js")
            with (scratch / "runtime.lock").open("w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                win = Windows(self.offline, self.update)
            self.update(win.version, runtime=win.version, targets=targets)
            with tempfile.TemporaryDirectory(prefix="pack-", dir=DRIVE) as work:
                self.data["staging"] = Path(work).name
                build = Path(work) / repo.name
                shutil.copytree(code, build)
                for target in targets:
                    win.install(build / target, shared=target.lower() in ("sharedfiles", "shared"))
                modules = []
                for root, dirs, _ in os.walk(build):
                    if "node_modules" in dirs:
                        modules.append((Path(root) / "node_modules").relative_to(work))
                        dirs.remove("node_modules")
                self.publish(rar, build.parent, modules, "modules")
