"""Extract the latest RARs into a clean directory and check Windows module resolution."""
import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from packer import REPOS, applications, archive_path, excluded
from runtime import DRIVE, Windows
from server import history


def verify(job, win):
    with TemporaryDirectory(prefix="verify-", dir=DRIVE) as tmp:
        root = Path(tmp)
        app = root / Path(job["repo"]).name
        for f in job["files"]:
            archive = archive_path(job, f)
            if not archive.is_file() or archive.stat().st_size != f["size"]:
                raise ValueError(f"Missing or incomplete RAR {archive}")
            names = subprocess.check_output(["unrar", "lb", "-cfg-", archive], text=True).splitlines()
            for name in names:
                p = Path(name)
                if (not p.parts or p.parts[0] != app.name or ".." in p.parts
                        or any(c in name for c in '\\:*?"<>|\r\n')):
                    raise ValueError(f"Invalid archive entry {name}")
                if (f["kind"] == "code" and excluded(p)) or (
                        f["kind"] == "modules" and "node_modules" not in p.parts):
                    raise ValueError(f"Unexpected file in {f['kind']} archive: {name}")
            subprocess.run(["unrar", "x", "-cfg-", "-idq", "-o-", archive], check=True, cwd=root)
        for target in job.get("targets", []):
            cwd = app / target
            win.check(cwd)
            lock = cwd / "package-lock.json"
            if lock.is_file():
                for name, meta in json.loads(lock.read_bytes()).get("packages", {}).items():
                    if meta.get("link") and not (cwd / name / "package.json").is_file():
                        raise ValueError(f"Missing portable npm package {name}")
        print(f"Verified {app.name} at {job['commit'][:8]}", flush=True)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("repos", nargs="*", help="repo paths, defaults to all")
    names = args.parse_args().repos or [str(p.relative_to(REPOS)) for p in applications()]
    win = Windows(offline=True)
    jobs = history()
    for name in names:
        match = next((j for j in jobs if j["repo"] == name and j["mode"] == "both"), None)
        if not match or match["status"] not in ("ready", "unchanged"):
            raise SystemExit(f"{name}: no completed pair yet")
        verify(match, win)
