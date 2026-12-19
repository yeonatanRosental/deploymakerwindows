"""Local pairing and generic package alerts through ntfy.sh."""
import base64
import http.client
import json
import os
import re
import secrets
import subprocess
import tempfile


def settings(out):
    try:
        config = json.loads((out / "phone.json").read_bytes())
        if isinstance(config, dict) and re.fullmatch(r"rp-[a-f0-9]{32}", str(config.get("topic"))):
            return {"topic": config["topic"], "enabled": config.get("enabled") is True}
    except (OSError, ValueError):
        pass
    return {}


def _save(out, config):
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=out, mode="w", delete=False) as temp:
        json.dump(config, temp)
    os.replace(temp.name, out / "phone.json")


def _qr(text):
    # Keep the subscription off remote QR generators and the process command line.
    try:
        image = subprocess.run(["qrencode", "-t", "PNG", "-s", "6", "-m", "4", "-o", "-"],
                               input=text.encode(), capture_output=True, check=True, timeout=3)
        return base64.b64encode(image.stdout).decode("ascii")
    except (OSError, subprocess.SubprocessError):
        return None  # Manual subscription still works.


def pair(out):
    config = settings(out)
    if not config:
        config = dict(topic="rp-" + secrets.token_hex(16), enabled=False)
        _save(out, config)
    topic = config["topic"]
    return dict(**config, android=_qr(f"ntfy://ntfy.sh/{topic}?display=RepoPack"), iphone=_qr(topic))


def send(topic, *, test=False):
    """Send a fixed message only. Never include manifest data or repository identifiers."""
    text = ("Test alert. Your phone can receive RepoPack notifications." if test else
            "Package declarations changed. Open RepoPack on your PC to review the differences.")
    publish(topic, text)


def publish(topic, text):
    """Publish a fixed alert, numbered summary or menu with locally configured aliases."""
    payload = json.dumps(dict(topic=topic, title="RepoPack", message=text))
    client = http.client.HTTPSConnection("ntfy.sh", timeout=8)
    try:
        client.request("POST", "/", payload, {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise OSError("Push service unavailable")
        result = json.loads(response.read(8192))
        if (not isinstance(result, dict) or result.get("event") != "message"
                or result.get("topic") != topic or not result.get("id")):
            raise OSError("Unexpected push service response")
    except (http.client.HTTPException, ValueError) as exc:
        raise OSError("Push service unavailable") from exc
    finally:
        client.close()


def configure(out, action):
    if action == "pair":
        return pair(out)
    config = settings(out)
    if not config:
        raise ValueError("Reopen Phone alerts to pair this device.")
    if action == "test":
        send(config["topic"], test=True)
    elif action == "enable":
        config["enabled"] = True
        _save(out, config)
    elif action == "disable":
        # Retire the previous topic. Pairing again will generate a fresh one.
        (out / "phone.json").unlink(missing_ok=True)
        config["enabled"] = False
    else:
        raise ValueError("Unknown phone action.")
    return {"enabled": config["enabled"]}
