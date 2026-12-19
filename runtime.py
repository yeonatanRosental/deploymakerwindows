"""Provision a local Windows Node distribution and run it inside a private Wine prefix."""
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

HOME = Path(__file__).resolve().parent
TOOLS = HOME / ".tools"
PREFIX = TOOLS / "wine"
DRIVE = PREFIX / "drive_c"
NODE = "node-v24.24.0-win-x64"
NODE_SHA = "97cde0e6f2bfc44422cdb37ea507ca06f257b8bd70852ee532d44684e46561fc"
RAR_NAME = "rarlinux-x64-723.tar.gz"
RAR_SHA = "759b4b6aa0d9f77131882162951193f3a0e54bf60e1d8dc4255aa308accab588"
NODE_EXE = r"C:\node24\node.exe"
NPM = r"C:\node24\node_modules\npm\bin\npm-cli.js"


def download(url, sha, cached=None):
    TOOLS.mkdir(mode=0o700, exist_ok=True)
    archive = TOOLS / url.rsplit("/", 1)[1]
    if cached and cached.is_file():
        archive = cached
    if not archive.exists():
        temp = archive.with_suffix(".part")
        subprocess.run(["curl", "-fSL", "--retry", "2", "-o", temp, url], check=True)
        if hashlib.sha256(temp.read_bytes()).hexdigest() != sha:
            raise RuntimeError(f"Invalid SHA-256 for {temp}")
        temp.replace(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != sha:
        raise RuntimeError(f"Invalid SHA-256 for {archive}")
    return archive


def rar_program():
    if exe := shutil.which("rar"):
        return exe
    exe = TOOLS / "rar/rar"
    if not exe.is_file():
        archive = download("https://www.rarlab.com/rar/" + RAR_NAME, RAR_SHA,
                           Path.home() / ".cache/yay/rar" / RAR_NAME)
        with tarfile.open(archive) as compressed:
            for name in ("rar/rar", "rar/license.txt", "rar/readme.txt"):
                compressed.extract(name, TOOLS, filter="data")
    return str(exe)


class Windows:
    def __init__(self, offline=False, progress=print):
        self.progress = progress
        if not shutil.which("wine"):
            raise RuntimeError("Install 64-bit Wine before running WindowsPack")
        self.offline = offline
        # Avoid passing the shell's npm credentials, proxy tokens or build options to scripts.
        self.env = {key: os.environ[key] for key in ("HOME", "USER", "PATH", "LANG", "XDG_RUNTIME_DIR")
                    if key in os.environ}
        self.env.update(WINEPREFIX=str(PREFIX), WINEDEBUG="-all", WINEPATH=r"C:\node24",
                        WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d",
                        CI="true", HUSKY="0", NPM_CONFIG_UPDATE_NOTIFIER="false",
                        NPM_CONFIG_AUDIT="false", NPM_CONFIG_FUND="false")
        TOOLS.mkdir(mode=0o700, exist_ok=True)
        if not (TOOLS / NODE / "node.exe").exists():
            archive = download(f"https://nodejs.org/dist/v24.24.0/{NODE}.zip", NODE_SHA)
            with zipfile.ZipFile(archive) as compressed:
                compressed.extractall(TOOLS)
        if not (PREFIX / "system.reg").exists():
            subprocess.run(["wineboot", "-i"], env=self.env, check=True, timeout=120)
        link = DRIVE / "node24"
        if not link.is_symlink():
            link.symlink_to("../../" + NODE, target_is_directory=True)
        if link.resolve() != TOOLS / NODE:
            raise RuntimeError(f"Unexpected Node directory at {link}")
        version = self.run(DRIVE, "-p", "process.platform+' '+process.arch+' '+process.version")
        if version != "win32 x64 v24.24.0":
            raise RuntimeError(f"Unexpected Node runtime: {version}")
        self.version = version + " / npm " + self.run(DRIVE, NPM, "-v")
        print(self.version, flush=True)

    def run(self, cwd, *args):
        # A Unix pipe can look like a directory to node.exe under Wine.
        with tempfile.TemporaryFile() as log:
            proc = subprocess.run(["wine", NODE_EXE, *args], cwd=cwd, env=self.env,
                                  stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=2700)
            log.seek(0)
            output = log.read().decode(errors="replace").replace("\r", "").strip()
        if proc.returncode:
            raise RuntimeError(f"{cwd.name}: Windows Node exited {proc.returncode}\n{output[-4000:]}")
        return output

    def install(self, directory, shared=False):
        manifest = directory / "package.json"
        original = manifest.read_bytes()
        package = json.loads(original)
        scripts = package.get("scripts", {})
        # A staged checkout has no Git hooks to register. Root fan-out scripts would
        # reinstall the children with different options, so run those children directly.
        if scripts.get("prepare") in ("sh ../.githooks/install.sh", "npm run hooks:install"):
            del scripts["prepare"]
        if scripts.get("prepare") == "npm run setup" and "npm ci --prefix sharedFiles" in scripts.get("setup", ""):
            del scripts["prepare"]
        if scripts.get("postinstall", "").startswith("npm --prefix sharedFiles install &&"):
            del scripts["postinstall"]
        flags = ["--include=dev", "--include=optional", "--install-links",
                 "--fetch-retries=2", "--fetch-retry-mintimeout=1500", "--fetch-timeout=60000",
                 "--offline" if self.offline else "--prefer-offline"]
        try:
            if scripts != json.loads(original).get("scripts", {}):
                manifest.write_text(json.dumps(package, ensure_ascii=False), encoding="utf-8")
            for command in ("install", "ci"):
                self.progress(f"{directory.name} · npm {command} --include=dev")
                self.run(directory, NPM, command, *flags)
            if shared and "build" in scripts:
                self.progress(f"{directory.name} · npm run build")
                self.run(directory, NPM, "run", "build")
        finally:
            manifest.write_bytes(original)
        if package.get("workspaces"):
            self.copy_workspaces(directory)
        self.check(directory)

    def check(self, directory):
        # Run from the package so module resolution uses only the staged dependencies.
        result = self.run(directory, "-e", (HOME / "check.cjs").read_text())
        self.progress(f"{directory.name} · {result}")

    def copy_workspaces(self, directory):
        # Wine represents junctions with special, non-portable directory entries.
        # Copy actual packages in dependency order instead of archiving these links.
        from graphlib import TopologicalSorter
        lock = json.loads((directory / "package-lock.json").read_bytes())
        links = {}
        for dest, info in lock["packages"].items():
            if not info.get("link"):
                continue
            src = (directory / info["resolved"]).resolve()
            target = directory / dest
            if not src.is_relative_to(directory) or not target.parent.resolve().is_relative_to(directory):
                raise ValueError("External npm workspace link")
            meta = json.loads((src / "package.json").read_bytes())
            if dest != "node_modules/" + meta["name"] or ".." in Path(dest).parts:
                raise ValueError(f"Unexpected workspace location {dest}")
            for entry in (target, target.with_name(target.name + "?")):
                if entry.is_symlink():
                    entry.unlink()
                elif entry.is_dir():
                    entry.rmdir()
            links[meta["name"]] = (src, target, meta)
        graph = TopologicalSorter()
        for name, (_, _, meta) in links.items():
            deps = set().union(*(meta.get(k, {}) for k in ("dependencies", "devDependencies", "peerDependencies")))
            graph.add(name, *deps.intersection(links))
        for name in graph.static_order():
            src, target, meta = links[name]
            self.progress(f"Preparing workspace {name}")
            if "dist" in meta.get("files", []) and "build" in meta.get("scripts", {}):
                self.run(directory, NPM, "run", "build", "--workspace", name)
                target.mkdir(parents=True)
                shutil.copy2(src / "package.json", target / "package.json")
                shutil.copytree(src / "dist", target / "dist")
            else:
                shutil.copytree(src, target, ignore=shutil.ignore_patterns("node_modules", "dist"))
