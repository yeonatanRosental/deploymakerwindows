"""Local-only repository browser, job queue and desktop RAR selection."""
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from runtime import DRIVE
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlsplit

import package_checks
import mail_alerts
import phone_alerts
import phone_menu
from packer import APP_NAMES, HOME, OUT, REPOS, Job, applications, archive_path, check_packages, components, git, remote

PORT = 8791
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
TOKEN = secrets.token_urlsafe(24)
JOBS = ThreadPoolExecutor(max_workers=2)
PHONE_RESULTS = ThreadPoolExecutor(max_workers=1, thread_name_prefix="phone-result")
LOCK = threading.Lock()
CHECKING = set()
EMAIL_SETUP = threading.Lock()
PHONE_SETUP = threading.Lock()
JOB_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{10}")


def load_code_whitening_service_url(path):
    """Read just this setting, without sourcing the file or exporting it to builds."""
    key = "CODE_WHITENING_SERVICE_URL"
    value = os.environ.get(key, "")
    if key not in os.environ and path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            name, sep, raw = line.partition("=")
            if sep and name.strip() == key:
                value = raw.strip()
                if len(value) >= 2 and value[0] in ("'", '"') and value[0] == value[-1]:
                    value = value[1:-1]
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme == "https" and parsed.hostname and parsed.port != 0
                and parsed.username is None and not re.search(r"[\s\\?#\x00-\x1f\x7f]", value)):
            return value
    except ValueError:
        pass
    raise ValueError(f"{key} must be an HTTPS URL without credentials, query or fragment")


CODE_WHITENING_SERVICE_URL = load_code_whitening_service_url(HOME / ".env")


def repository_info(repo):
    local = git(repo, "rev-parse", "--abbrev-ref", "HEAD").decode().strip()
    try:
        label = urlsplit(remote(repo)).path.strip("/").removesuffix(".git")
    except (ValueError, subprocess.CalledProcessError):
        label = "Local checkout"
    targets = components(repo)
    return dict(id=str(repo.relative_to(REPOS)), name=repo.name, remote=label,
                branch="dev", mainBranch=package_checks.main_branch(repo.name), local=local,
                packages=[p if p != "." else "Root" for p in targets])


def read_job(folder):
    if not JOB_ID.fullmatch(folder.name) or folder.is_symlink():
        return
    try:
        job = json.loads((folder / "job.json").read_bytes())
    except (OSError, ValueError):
        return
    if job.get("id") != folder.name or job.get("repo") not in APP_NAMES:
        return
    if job["status"] in ("running", "queued") and job.get("pid"):
        try:
            os.kill(job["pid"], 0)
        except ProcessLookupError:
            job.update(status="failed")
            job["log"].append("Build interrupted. Start a new build to retry.")
    return job


def history():
    grouped = {}
    if OUT.is_dir():
        for folder in sorted(OUT.iterdir(), reverse=True):
            if job := read_job(folder):
                group = grouped.setdefault(job["repo"], [])
                if len(group) < 40 or job["status"] in ("running", "queued"):
                    group.append(job)
    return sorted((j for rows in grouped.values() for j in rows),
                  key=lambda j: j["created"], reverse=True)


def timer_active():
    try:
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", "windowspack.timer"],
                              capture_output=True, timeout=3).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# Never walk dependency trees in HTTP threads. All tabs share one pending scan.
STATS_LOCK = threading.Lock()
COUNTER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="install-count")
SCAN = None
COUNT_INTERVAL = 8
COUNTS = {}


def count_installs(stages):
    folders = list(DRIVE.glob("pack-*"))
    for key, (repo, staging) in stages.items():
        _, stage, _ = key
        roots = [d / repo for d in folders if (staging is None or staging == d.name)
                 and (d / repo).is_dir()]
        count = None
        if len(roots) == 1:
            path = roots[0] / (stage if stage != repo else ".") / "node_modules"
            if path.is_dir() and not path.is_symlink():
                count = sum(len(files) for _, _, files in os.walk(path))
        with STATS_LOCK:
            COUNTS[key] = (time.monotonic(), count)


def dashboard_jobs():
    global SCAN
    rows = history()
    with STATS_LOCK:
        now = time.monotonic()
        active = set()
        due = {}
        for row in rows:
            if row["status"] != "running":
                continue
            stage, marker, cmd = row["log"][-1].partition(" · npm ")
            if not marker or not cmd.startswith(("install ", "ci ")):
                continue
            if stage.lower() not in ("sharedfiles", "shared", "frontend", "backend") and stage != row["repo"]:
                continue
            key = (row["id"], stage, cmd)
            active.add(key)
            measured, count = COUNTS.get(key, (None, None))
            if count is not None:
                row["installedFiles"] = count
            if measured is None or now - measured >= COUNT_INTERVAL:
                due[key] = (row["repo"], row.get("staging"))
        for key in set(COUNTS) - active:
            del COUNTS[key]
        if due and (SCAN is None or SCAN.done()):
            SCAN = COUNTER.submit(count_installs, due)
    return rows


def activity():
    return dict(jobs=dashboard_jobs(), checks={name: package_checks.read(OUT, name) for name in APP_NAMES},
                emailEnabled=bool(mail_alerts.settings(OUT).get("sender")),
                phoneEnabled=bool(phone_alerts.settings(OUT).get("enabled")))


def verified_archive(job_id, kind):
    """Resolve the original RAR, including reused archives, from server-side metadata."""
    try:
        job = read_job(OUT / job_id)
        if job:
            entry = next(f for f in job["files"] if f["kind"] == kind)
            return archive_path(job, entry)
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None


def reveal_archive(path):
    """Select the exact RAR in the desktop file manager, or open its containing folder."""
    interface = "org.freedesktop.FileManager1"
    try:
        subprocess.run(["busctl", "--user", "--timeout=4s", "call", interface,
                        "/org/freedesktop/FileManager1", interface, "ShowItems",
                        "ass", "1", path.as_uri(), ""], check=True, timeout=5, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        # Some desktops associate directories with a terminal. Prefer a file manager.
        dolphin = "/usr/share/applications/org.kde.dolphin.desktop"
        command = ["gio", "launch", dolphin] if os.path.isfile(dolphin) else ["gio", "open"]
        subprocess.run([*command, path.parent], check=True, timeout=5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Handler(BaseHTTPRequestHandler):
    def send_headers(self, status, content_type, length):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")

    def reply(self, value, status=200, mime="application/json; charset=utf-8"):
        data = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_headers(status, mime, len(data))
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        return (self.headers.get("Host") in HOSTS and
                self.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none"))

    def do_GET(self):
        route = urlsplit(self.path).path
        if not self.local() and not (self.headers.get("Host") in HOSTS and route == "/"):
            return self.reply({"error": "Local access only"}, 403)
        if route in ("/", "/ui.js", "/styles.css", "/mark.svg", "/wired.js",
                     "/images/eyes.webp", "/images/wired.webp", "/images/hood.jpg",
                     "/images/lain-wires.jpg", "/images/navi.jpg", "/images/wires.jpg", "/images/street.jpg"):
            asset = HOME / "web" / ("index.html" if route == "/" else route[1:])
            mime = mimetypes.guess_type(asset)[0]
            return self.reply(asset.read_bytes(), mime=mime if mime.startswith("image/") else mime + "; charset=utf-8")
        if route == "/api/state":
            return self.reply(dict(repos=[repository_info(r) for r in applications()],
                                   codeWhiteningServiceEnabled=bool(CODE_WHITENING_SERVICE_URL),
                                   phoneProjects=list(phone_menu.SYSTEMS.items()),
                                   **activity(), scheduled=timer_active(), token=TOKEN))
        if route == "/api/activity":
            return self.reply(activity())
        if route == "/api/jobs":
            return self.reply(dashboard_jobs())
        match = re.fullmatch(r"/download/([a-f0-9-]+)/(code|modules)", route)
        if match and not CODE_WHITENING_SERVICE_URL and (path := verified_archive(*match.groups())):
            with path.open("rb") as archive:
                self.send_headers(200, "application/vnd.rar", os.fstat(archive.fileno()).st_size)
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(path.name))
                self.end_headers()
                try:
                    shutil.copyfileobj(archive, self.wfile)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            return
        self.reply({"error": "File unavailable"}, 404)

    def do_POST(self):
        if (not self.local() or self.headers.get("Origin") != "http://" + self.headers["Host"]
                or self.headers.get("X-RepoPack") != TOKEN):
            return self.reply({"error": "Reload this page and try again."}, 403)
        match = re.fullmatch(r"/api/reveal/([a-f0-9-]+)/(code|modules)", self.path)
        if match and CODE_WHITENING_SERVICE_URL:
            path = verified_archive(*match.groups())
            if not path:
                return self.reply({"error": "This RAR is missing or incomplete. Rebuild it first."}, 404)
            try:
                reveal_archive(path)
            except (OSError, subprocess.SubprocessError):
                return self.reply({"error": "Could not open the RAR folder. Check your desktop session."}, 503)
            return self.reply({"opened": True, "codeWhiteningServiceUrl": CODE_WHITENING_SERVICE_URL})
        if self.path.startswith("/api/phone/"):
            action = self.path.removeprefix("/api/phone/")
            if not PHONE_SETUP.acquire(blocking=False):
                return self.reply({"error": "A phone setup action is already running."}, 409)
            try:
                return self.reply(phone_alerts.configure(OUT, action))
            except ValueError as exc:
                return self.reply({"error": str(exc)}, 400)
            except OSError:
                message = ("Test failed. Check your connection to ntfy.sh and try again."
                           if action == "test" else "Could not update local phone settings.")
                return self.reply({"error": message}, 502)
            finally:
                PHONE_SETUP.release()
        if self.path == "/api/setup-email":
            if not EMAIL_SETUP.acquire(blocking=False):
                return self.reply({"error": "Email setup is already open on the desktop."}, 409)
            try:
                saved = mail_alerts.setup(OUT)
                return self.reply(dict(saved=saved))
            except ValueError as exc:
                return self.reply({"error": str(exc)}, 400)
            except (OSError, subprocess.SubprocessError):
                return self.reply({"error": "Email setup failed. Check your Gmail app password, network and keyring."}, 502)
            finally:
                EMAIL_SETUP.release()
        if self.path not in ("/api/jobs", "/api/check-packages"):
            return self.reply({"error": "Unknown route"}, 404)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 2048:
                raise ValueError
            body = json.loads(self.rfile.read(size))
            repo = next(r for r in applications() if str(r.relative_to(REPOS)) == body["repo"])
        except (KeyError, ValueError, TypeError, StopIteration):
            return self.reply({"error": "Choose a repository."}, 400)
        if self.path == "/api/check-packages":
            with LOCK:
                if repo in CHECKING:
                    return self.reply({"error": "A package check is already running."}, 409)
                CHECKING.add(repo)
            try:
                return self.reply(check_packages(repo))
            finally:
                with LOCK:
                    CHECKING.discard(repo)
        try:
            source, mode = body["source"], body["mode"]
            if source not in ("local", "latest") or mode not in ("code", "modules", "both"):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            return self.reply({"error": "Choose a repository and at least one archive."}, 400)
        phone_key = body.get("phoneKey")
        if "phoneKey" in body and (source != "latest" or repo.name not in phone_menu.SYSTEMS
                                   or not phone_menu.paired_topic(OUT, phone_key)):
            return self.reply({"error": "Phone build unavailable."}, 403)
        with LOCK:
            running = [j for j in history() if j["status"] in ("queued", "running")]
            for j in running:
                if (j["repo"], j["source"], j["mode"]) == (body["repo"], source, mode):
                    return self.reply({"error": "This build is already in progress."}, 409)
            if len(running) >= 16:
                return self.reply({"error": "Queue is full. Try again after a build finishes."}, 429)
            job = Job(repo, source, mode, "phone" if phone_key else "web")
            build = JOBS.submit(job.run)
            if phone_key:
                build.add_done_callback(lambda _: PHONE_RESULTS.submit(
                    phone_menu.completed, OUT, phone_key, job.data))
            return self.reply(dict(id=job.id), 202)


if __name__ == "__main__":
    os.environ.pop("CODE_WHITENING_SERVICE_URL", None)
    os.umask(0o077)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"RepoPack at http://127.0.0.1:{PORT}", flush=True)
    server.serve_forever()
