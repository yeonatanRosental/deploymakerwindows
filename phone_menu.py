"""Numbered choices for the paired ntfy topic. Only configured projects are eligible."""
import hashlib
import json
import re

import packer
import phone_alerts


def configured_systems(names, path):
    """Keep the explicit repo order. Never use a checkout's name as its default label."""
    aliases = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(aliases, dict):
        raise ValueError("phone-aliases.json must be an object mapping projects to labels")
    choices = {}
    for number, name in enumerate(names, 1):
        label = aliases.get(name, f"מערכת {number}")
        if (not isinstance(label, str) or not re.fullmatch(r"[\w .-]{1,24}", label)
                or label.strip() != label or label.isdecimal() or label in choices.values()):
            raise ValueError("Use distinct phone aliases of 1–24 characters with letters, spaces, digits, dots or hyphens")
        choices[name] = label
    return choices


# The phone menu and the package status reply share this order, even if a repo is missing.
SYSTEMS = configured_systems(packer.APP_NAMES, packer.HOME / "phone-aliases.json")
MODES = {"modules": "נוד מודולס", "code": "קוד", "both": "גם וגם"}
MENU_TTL = 300
BUILD = "תבנה"


def pairing_id(topic):
    return hashlib.sha256(topic.encode()).hexdigest()


def paired_topic(out, key):
    config = phone_alerts.settings(out)
    if config.get("enabled") and pairing_id(config["topic"]) == key:
        return config["topic"]


def parse(text):
    if text == "ביטול":
        return "cancel", None
    if re.fullmatch("0|[1-9][0-9]{0,5}", text):
        return "choice", int(text)
    if text == BUILD:
        return "start", None
    if text.startswith(BUILD + " "):
        name = text.removeprefix(BUILD + " ")
        for number, (repo, alias) in enumerate(SYSTEMS.items(), 1):
            if name in (alias, str(number)):
                return "start", repo


def prompt(repo):
    if repo:
        question = f"מה לבנות עבור {SYSTEMS[repo]}?"
        options = MODES
    else:
        question = "איזו מערכת לבנות?"
        options = SYSTEMS
    choices = [f"{n} · {label}" for n, label in enumerate(options.values(), 1)]
    return "\n".join([question, *choices, "שלחו מספר תוך 5 דקות, או כתבו ביטול."])


def advance(state, command, when):
    """Consume a menu step. Only a valid final selection can return a build tuple."""
    action, choice = command
    menu = state.pop("menu", None)
    revision = hashlib.sha256(json.dumps(SYSTEMS).encode()).hexdigest()
    if action == "start":
        if not SYSTEMS:
            return "לא הוגדרו מערכות לבנייה."
        repo = choice
    elif not menu:
        return None
    elif action == "cancel":
        return "בקשת הבנייה בוטלה."
    elif menu.get("revision") != revision:
        return f"רשימת המערכות השתנתה. שלחו שוב ״{BUILD}״."
    elif when >= menu["expires"]:
        return f"זמן הבחירה עבר. שלחו שוב ״{BUILD}״."
    else:
        repo = menu["repo"]
        options = MODES if repo else SYSTEMS
        if not 1 <= choice <= len(options):
            state["menu"] = menu
            return "מספר לא תקין.\n" + prompt(repo)
        if repo:
            return repo, tuple(MODES)[choice - 1]
        repo = tuple(SYSTEMS)[choice - 1]
    state["menu"] = dict(repo=repo, expires=when + MENU_TTL, revision=revision)
    return prompt(repo)


def completed(out, key, job):
    """Send only the requested aliases and result. Keep files and diagnostics on the PC."""
    topic = paired_topic(out, key)
    if not topic:
        return
    label = f"{SYSTEMS[job['repo']]} · {MODES[job['mode']]}"
    if job["status"] != "ready":
        text = f"❌ הבנייה נכשלה · {label}\nפרטים בלוח הבקרה במחשב."
    elif job["mode"] == "both" and not any(f["kind"] == "modules" for f in job["files"]):
        text = f"⚠️ {label}\nרק קובץ הקוד מוכן. פרטים בלוח הבקרה במחשב."
    else:
        text = f"✅ הבנייה הסתיימה · {label}\nהקבצים זמינים בלוח הבקרה במחשב."
    try:
        phone_alerts.publish(topic, text)
    except OSError:
        print("Could not send the phone build result.", flush=True)
