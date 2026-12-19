"""Local delivery of package alerts. Only the desktop dialog handles setup secrets."""
import json
import os
import re
import smtplib
import ssl
import subprocess
import tempfile
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from html import escape


def settings(out):
    try:
        data = json.loads((out / "email.json").read_bytes())
        if isinstance(data, dict) and data.get("recipient"):
            return data
    except (OSError, ValueError):
        pass
    return {}


def key(sender):
    return ["application", "windowspack", "service", "gmail-smtp", "account", sender]


def gmail():
    return smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=12, context=ssl.create_default_context())


def valid_sender(address):
    return bool(re.fullmatch(r"[a-zA-Z0-9.+_-]+@gmail\.com", address, re.I))


def setup(out):
    """Ask directly on the desktop and check the login without sending a test message."""
    previous = settings(out).get("recipient", "")
    prompt = ("Leave the recipient blank to keep " + escape(previous) + "."
              if previous else "Enter the address that should receive package alerts.")
    result = subprocess.run([
        "zenity", "--forms", "--title=RepoPack email alerts", "--width=490",
        "--text=" + prompt + "\nLeave the sender blank to use the same Gmail address.\n"
        "Create a Google app password at https://myaccount.google.com/apppasswords\n"
        "RepoPack will verify the login and save the app password in your desktop keyring.",
        "--add-entry=Recipient", "--add-entry=Gmail sender", "--add-password=Google app password",
        "--ok-label=Verify and save", "--timeout=300",
    ], capture_output=True, text=True, timeout=310)
    if result.returncode:
        return False
    address, _, login = result.stdout.partition("|")
    recipient = address.strip() or previous
    if not re.fullmatch(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", recipient, re.ASCII):
        raise ValueError("Enter one recipient email address.")
    sender, _, password = login.partition("|")
    sender = sender.strip() or recipient
    password = "".join(password.split())
    if not valid_sender(sender) or len(password) != 16:
        raise ValueError("Use a Gmail address and a 16-character Google app password.")
    with gmail() as client:
        client.login(sender, password)
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    subprocess.run(["secret-tool", "store", "--label=RepoPack Gmail alerts", *key(sender)],
                   input=password, text=True, capture_output=True, check=True, timeout=30)
    with tempfile.NamedTemporaryFile(dir=out, mode="w", delete=False) as temp:
        json.dump(dict(recipient=recipient, sender=sender), temp)
    os.replace(temp.name, out / "email.json")
    return True


def send(sender, recipient, name, report):
    secret = subprocess.run(["secret-tool", "lookup", *key(sender)], capture_output=True,
                            text=True, check=True, timeout=6).stdout.strip()
    if not secret:
        raise OSError("The mail login is unavailable")
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain="gmail.com")
    message["Subject"] = f"RepoPack | {name} | package.json changes on dev"
    base = report["mainBranch"]
    lines = [f"{name} has different package declarations on {base} and dev.",
             f"{base} ({report['main'][:8]}) → dev ({report['dev'][:8]})"]
    current = None
    for item in report["changes"]:
        if current != item["file"]:
            current = item["file"]
            lines.extend(("", current))
        before = item["main"] if item["main"] is not None else "absent"
        after = item["dev"] if item["dev"] is not None else "absent"
        lines.append(f"• {item['name']} ({item['section']})  {before} → {after}")
    message.set_content("\n".join(lines))
    with gmail() as client:
        client.login(sender, secret)
        client.send_message(message, from_addr=sender, to_addrs=[recipient])
