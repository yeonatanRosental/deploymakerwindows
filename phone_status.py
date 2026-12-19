"""Listen for package checks and interactive Windows build requests on the paired topic."""
import fcntl
import http.client
import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial

import packer
import phone_alerts
import phone_menu

COMMAND = "סטטוס"
MAX_AGE = 90
COOLDOWN = 10
MAX_LINE = 65536
DASHBOARD = "127.0.0.1:8791"


def summary(reports):
    """Use phone menu numbers without disclosing repository names, branches or values."""
    checked = time.strftime("%H:%M")
    total = len(reports)
    matches = sum(row["status"] == "match" for row in reports)
    if not total:
        return "לא נמצאו מערכות לבדיקה."
    if matches == total:
        return f"✅ אין הבדלים בחבילות. כל {total} המערכות תואמות.\nשעת הבדיקה: {checked}"
    differences = [(i, row["changes"]) for i, row in enumerate(reports, 1)
                   if row["status"] == "different"]
    missing = [str(i) for i, row in enumerate(reports, 1) if row["status"] == "unavailable"]
    lines = [f"📦 מצב החבילות בשעה {checked}",
             f"תואמות: {matches} | עם הבדלים: {len(differences)} | לא נבדקו: {len(missing)}"]
    for index, changes in differences:
        added = sum(item["main"] is None for item in changes)
        removed = sum(item["dev"] is None for item in changes)
        changed = len(changes) - added - removed
        lines.append(f"מערכת {index} · נוספו {added}, הוסרו {removed}, השתנו {changed}")
    if missing:
        lines.append("לא ניתן לבדוק: " + ", ".join(missing))
    lines.append("המספור לפי תפריט הבנייה בטלפון.")
    return "\n".join(lines)


def check_now():
    repos = {repo.name: repo for repo in packer.applications()}

    def check(name):
        if name in repos:
            try:
                return packer.compare_packages(repos[name], fetcher=partial(packer.fetch, timeout=12))
            except Exception:
                # One unreadable checkout must not cause an all-clear or leak an exception.
                pass
        return {"status": "unavailable"}

    with ThreadPoolExecutor(max_workers=5) as pool:
        return summary(list(pool.map(check, phone_menu.SYSTEMS)))


def enabled(out, topic):
    current = phone_alerts.settings(out)
    return current.get("enabled") and current.get("topic") == topic


def dashboard_request(method, path, *, payload=None, token=None):
    client = http.client.HTTPConnection(DASHBOARD, timeout=10)
    try:
        headers = {"Origin": "http://" + DASHBOARD, "Content-Type": "application/json"}
        if token:
            headers["X-RepoPack"] = token
        client.request(method, path, json.dumps(payload) if payload else None, headers)
        response = client.getresponse()
        return response.status, json.loads(response.read(16 * 1024 * 1024))
    finally:
        client.close()


def queue_build(out, topic, repo, mode):
    # The running dashboard owns the queue, workers and duplicate checks. Never retry a POST.
    if repo not in phone_menu.SYSTEMS or mode not in phone_menu.MODES:
        raise ValueError("Invalid build selection")
    label = f"{phone_menu.SYSTEMS[repo]} · {phone_menu.MODES[mode]}"
    try:
        status, state = dashboard_request("GET", "/api/state")
        if (status != 200 or not state.get("token") or not enabled(out, topic)
                or state.get("phoneProjects") != [[name, label] for name, label in phone_menu.SYSTEMS.items()]):
            raise OSError("Dashboard unavailable")
        payload = dict(repo=repo, mode=mode, source="latest", phoneKey=phone_menu.pairing_id(topic))
        status, result = dashboard_request("POST", "/api/jobs", payload=payload, token=state["token"])
        if status == 202 and result.get("id"):
            return f"⏳ הבנייה נוספה לתור · {label}\nאשלח עדכון בסיום."
        if status == 409:
            return f"הבנייה כבר בתור או בתהליך · {label}"
        if status == 429:
            return "תור הבנייה מלא. נסו שוב מאוחר יותר."
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        pass
    return "לא התקבל אישור לבנייה. בדקו את התור בלוח הבקרה במחשב לפני ניסיון נוסף."


@contextmanager
def command_state(out, topic):
    """Serialize menu updates and persist consumed IDs before dispatching any build."""
    path = out / "phone-status.json"
    topic_id = phone_menu.pairing_id(topic)
    with (out / "phone-status.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            previous = json.loads(path.read_bytes())
        except (OSError, ValueError):
            previous = {}
        if not isinstance(previous, dict) or previous.get("topicId") != topic_id:
            previous = dict(topicId=topic_id)
        yield previous
        with tempfile.NamedTemporaryFile(mode="w", dir=out, delete=False) as temp:
            json.dump(previous, temp)
        os.replace(temp.name, path)


def handle(out, topic, event):
    if (not isinstance(event, dict) or event.get("event") != "message" or event.get("topic") != topic
            or not isinstance(event.get("message"), str)
            or not isinstance(event.get("id"), str) or not 0 < len(event["id"]) <= 128
            or type(event.get("time")) is not int or not -10 <= time.time() - event["time"] <= MAX_AGE):
        return False
    message = event["message"].strip()
    status = message == COMMAND
    command = phone_menu.parse(message)
    if (not status and not command) or not enabled(out, topic):
        return False
    when, event_id = event["time"], event["id"]
    with command_state(out, topic) as state:
        # Multiple choices may have the same timestamp. Keep every ID in the replay window.
        cutoff = time.time() - MAX_AGE
        seen = state["seen"] = {k: v for k, v in state.get("seen", {}).items() if v >= cutoff}
        if event_id in seen or event_id == state.get("id"):
            return False
        seen[event_id] = when
        if status:
            if when < state.get("time", 0) + COOLDOWN:
                return False
            state.update(id=event_id, time=when)
        else:
            if when < state.get("lastMenuEvent", 0):
                return False
            state["lastMenuEvent"] = when
            reply = phone_menu.advance(state, command, when)
            if not reply:
                return False
            if "menu" in state:
                state["menu"]["prompt"] = event_id
    if status:
        reply = check_now()
    elif isinstance(reply, tuple):
        if not enabled(out, topic):
            return False
        reply = queue_build(out, topic, *reply)
    if respond(out, topic, reply):
        return True
    if not status and enabled(out, topic):
        # A lost prompt must never leave an invisible menu waiting for a stray number.
        with command_state(out, topic) as state:
            if state.get("menu", {}).get("prompt") == event_id:
                del state["menu"]
    return False


def respond(out, topic, reply):
    for delay in (0, 3, 10):
        if delay:
            time.sleep(delay)
        if not enabled(out, topic):
            return False
        try:
            phone_alerts.publish(topic, reply)
            print("Phone reply accepted by ntfy.", flush=True)
            return True
        except OSError:
            continue
    print("Could not send phone reply.", flush=True)
    return False


def listen(out, topic):
    client = http.client.HTTPSConnection("ntfy.sh", timeout=90)
    try:
        client.request("GET", f"/{topic}/json?since={MAX_AGE}s")
        stream = client.getresponse()
        if stream.status != 200:
            raise OSError("Subscription unavailable")
        print("Listening for phone requests.", flush=True)
        while enabled(out, topic):
            line = stream.readline(MAX_LINE + 1)
            if not line or len(line) > MAX_LINE:
                raise OSError("Subscription interrupted")
            try:
                event = json.loads(line)
            except ValueError:
                continue
            handle(out, topic, event)
    finally:
        client.close()


def main():
    os.umask(0o077)
    delay = 2
    while True:
        config = phone_alerts.settings(packer.OUT)
        if not config.get("enabled"):
            time.sleep(3)
            continue
        started = time.monotonic()
        try:
            listen(packer.OUT, config["topic"])
        except (OSError, http.client.HTTPException):
            # The URL includes the topic. Never log HTTP errors, URLs or incoming messages.
            if time.monotonic() - started > 60:
                delay = 2
            print("Status listener disconnected. Reconnecting.", flush=True)
            time.sleep(delay)
            delay = min(60, delay * 2)


if __name__ == "__main__":
    main()
