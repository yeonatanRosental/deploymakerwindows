"""Compare declared npm packages on two Git snapshots, independently of RAR reuse."""
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import mail_alerts
import phone_alerts


SECTIONS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies",
            "peerDependenciesMeta", "overrides")


def load_branches(path):
    """Local overrides map selected repository names to comparison branches."""
    if not path.exists():
        return {}
    branches = json.loads(path.read_bytes())
    if not isinstance(branches, dict):
        raise ValueError("branches.json must map repository names to branch names")
    for branch in branches.values():
        if (not isinstance(branch, str) or branch.startswith("-") or "\0" in branch
                or subprocess.run(["git", "check-ref-format", "refs/heads/" + branch],
                                  capture_output=True).returncode):
            raise ValueError("Invalid comparison branch in branches.json")
    return branches


BRANCHES = load_branches(Path(__file__).with_name("branches.json"))


def main_branch(name):
    return BRANCHES.get(name, "main")


def declarations(manifest):
    if not isinstance(manifest, dict):
        raise ValueError("Invalid package.json")
    result = {}
    for section in SECTIONS:
        packages = manifest.get(section, {})
        if not isinstance(packages, dict):
            raise ValueError("Invalid package declarations")
        for name, value in packages.items():
            result[section, name] = value
    bundled = manifest.get("bundleDependencies", manifest.get("bundledDependencies", []))
    if bundled is True:
        bundled = list(manifest.get("dependencies", {}))
    if bundled:
        if not isinstance(bundled, list):
            raise ValueError("Invalid bundleDependencies")
        for name in bundled:
            result["bundleDependencies", name] = "bundled"
    return result


def display(value):
    # A Git/registry spec can contain credentials. Compare the original in memory only.
    if not isinstance(value, str):
        value = json.dumps(value, sort_keys=True, separators=(", ", ": "))
    if re.search(r"://|git@|[?&#]|\$\{", value):
        return "(source hidden)"
    return value


def differences(main, dev):
    changes = []
    for path in sorted(main.keys() | dev.keys()):
        before = declarations(main.get(path, {}))
        after = declarations(dev.get(path, {}))
        for key in sorted(before.keys() | after.keys()):
            if key in before and key in after and before[key] == after[key]:
                continue
            section, package = key
            changes.append(dict(file=path, section=section, name=package,
                                main=display(before[key]) if key in before else None,
                                dev=display(after[key]) if key in after else None))
    return changes


def read(out, name):
    try:
        return json.loads((out / "package-checks" / (name + ".json")).read_bytes())
    except (OSError, ValueError):
        return {}


def _deliver(channel, destination, report, previous, send):
    """Only successful deliveries suppress repeats. A match clears both delivery records."""
    if report["status"] == "match":
        return
    key = "last" + channel.capitalize()
    status = channel + "Status"
    if previous.get(key):
        report[key] = previous[key]
    if report["status"] != "different":
        return
    if not destination:
        report[status] = "unconfigured"
        return
    identity = [destination, report["mainBranch"], report["changes"]]
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    if report.get(key) != fingerprint:
        try:
            send()
        except (OSError, ValueError, subprocess.SubprocessError):
            report[status] = "retry"
            print(f"{channel.capitalize()} alert failed. Will retry on the next comparison.", flush=True)
            return
        report[key] = fingerprint
    report[status] = "sent"


def save(out, name, report):
    report["mainBranch"] = main_branch(name)
    report["checked"] = int(time.time())
    folder = out / "package-checks"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    # A dashboard check and the nightly job can finish together.
    with (folder / (name + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        previous = read(out, name)
        phone = phone_alerts.settings(out)
        _deliver("phone", phone.get("topic") if phone.get("enabled") else None, report, previous,
                 lambda: phone_alerts.send(phone["topic"]))
        mail = mail_alerts.settings(out)
        _deliver("email", mail.get("recipient") if mail.get("sender") else None, report, previous,
                 lambda: mail_alerts.send(mail["sender"], mail["recipient"], name, report))
        with tempfile.NamedTemporaryFile(dir=folder, mode="w", delete=False) as temp:
            json.dump(report, temp)
        os.replace(temp.name, folder / (name + ".json"))
    if report["status"] == "different" and (previous.get("changes") != report["changes"]
                                           or previous.get("mainBranch", "main") != report["mainBranch"]):
        count = len(report["changes"])
        try:
            subprocess.run(["notify-send", "--app-name=RepoPack", f"{name} · {report['mainBranch']} vs dev",
                            f"{count} package.json {'difference' if count == 1 else 'differences'}. "
                            "Open RepoPack for package names and versions."],
                           timeout=3, capture_output=True)
        except (OSError, subprocess.TimeoutExpired):
            pass  # The persistent dashboard alert works without a desktop notification service.
    return report


def summary(report):
    if report["status"] == "unavailable":
        return "Package check unavailable. " + report["reason"]
    branch = report["mainBranch"]
    if report["status"] == "match":
        return f"{branch} and dev declare the same packages."
    changes = report["changes"]
    files = sorted({item["file"] for item in changes})
    label = "difference" if len(changes) == 1 else "differences"
    return f"Warning · {branch} vs dev · {len(changes)} package {label} in " + ", ".join(files)
