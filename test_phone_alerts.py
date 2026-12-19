"""Local ntfy pairing tests and simulated phone delivery. No network or live topics."""
import base64
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import package_checks
import phone_alerts
import server


class PhonePairing(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.connection = self.enterContext(patch("phone_alerts.http.client.HTTPSConnection"))
        self.topic = "rp-" + "a" * 32
        self.enterContext(patch("phone_alerts.secrets.token_hex", return_value=self.topic[3:]))

    @unittest.skipUnless(shutil.which("qrencode") and shutil.which("zbarimg"), "QR tools unavailable")
    def test_qr_codes_decode_to_subscription_and_plain_topic(self):
        pairing = phone_alerts.configure(self.out, "pair")
        for device, expected in (("android", f"ntfy://ntfy.sh/{self.topic}?display=RepoPack"),
                                 ("iphone", self.topic)):
            with self.subTest(device=device):
                png = base64.b64decode(pairing[device], validate=True)
                decoded = subprocess.run(["zbarimg", "--quiet", "--raw", "-"], input=png,
                                         capture_output=True, check=True, timeout=5)
                self.assertEqual(decoded.stdout.decode().strip(), expected)
        self.connection.assert_not_called()

    def test_pairing_is_local_and_opt_in_even_if_qr_encoder_is_missing(self):
        with patch("phone_alerts.subprocess.run", side_effect=FileNotFoundError):
            pair = phone_alerts.configure(self.out, "pair")
            self.assertEqual(pair["topic"], self.topic)
            self.assertFalse(pair["enabled"])
            self.assertIsNone(pair["android"])
            self.assertIsNone(pair["iphone"])
            self.assertEqual((self.out / "phone.json").stat().st_mode & 0o777, 0o600)
            phone_alerts.configure(self.out, "enable")
            self.assertTrue(phone_alerts.configure(self.out, "pair")["enabled"])
        self.connection.assert_not_called()

    def test_test_button_does_not_enable_future_alerts(self):
        with patch("phone_alerts._qr"):
            phone_alerts.configure(self.out, "pair")
        response = self.connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(dict(topic=self.topic, id="abc", event="message")).encode()
        result = phone_alerts.configure(self.out, "test")
        self.assertFalse(result["enabled"])
        self.assertFalse(phone_alerts.settings(self.out)["enabled"])
        payload = json.loads(self.connection.return_value.request.call_args.args[2])
        self.assertIn("test", payload["message"].lower())
        self.assertEqual(payload["topic"], self.topic)

    def test_regular_dashboard_poll_hides_notification_destinations(self):
        with patch("phone_alerts._qr"):
            phone_alerts.configure(self.out, "pair")
        phone_alerts.configure(self.out, "enable")
        (self.out / "email.json").write_text('{"sender":"from@example.org","recipient":"to@example.org"}')
        with patch.multiple(server, OUT=self.out, APP_NAMES=("ExampleApp",)):
            state = server.activity()
        self.assertTrue(state["phoneEnabled"])
        self.assertTrue(state["emailEnabled"])
        self.assertNotIn(self.topic, json.dumps(state))
        self.assertNotIn("@example.org", json.dumps(state))
        self.connection.assert_not_called()

    def test_invalid_publish_responses_are_failures(self):
        client = self.connection.return_value
        response = client.getresponse.return_value
        for status, raw in [(429, b""), (200, b"not json"), (200, b'{"event":"message","topic":"other","id":"x"}')]:
            with self.subTest(status=status, raw=raw):
                response.status, response.read.return_value = status, raw
                with self.assertRaises(OSError):
                    phone_alerts.send(self.topic)
                client.close.assert_called_once()
                client.reset_mock()


class PhoneDelivery(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.connection = self.enterContext(patch("phone_alerts.http.client.HTTPSConnection"))
        self.enterContext(patch("package_checks.subprocess.run"))  # No desktop notifications.
        self.enterContext(patch("phone_alerts._qr", return_value=None))
        self.mail = self.enterContext(patch("mail_alerts.send"))
        self.enterContext(patch.dict(package_checks.BRANCHES, {"ExampleApp": "release"}, clear=True))
        self.topic = phone_alerts.configure(self.out, "pair")["topic"]

    def check(self, version="2", commit="a"):
        if version is None:
            report = dict(status="unavailable", reason="Fetch failed")
        else:
            def manifest(v):
                return {"PrivateFolder/package.json": {"dependencies": {"private-package": v}}}
            changes = package_checks.differences(manifest("1"), manifest(version))
            report = dict(status="different" if changes else "match", main="b"*40,
                          dev=commit*40, changes=changes, extra=[])
        saved = package_checks.save(self.out, "ExampleApp", report)
        self.assertEqual(saved, package_checks.read(self.out, "ExampleApp"))
        self.assertNotIn(self.topic, json.dumps(saved))
        return saved

    def test_generic_json_only_and_correct_destination(self):
        phone_alerts.configure(self.out, "enable")
        client = self.connection.return_value
        response = client.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(dict(topic=self.topic, id="abc", event="message")).encode()
        self.assertEqual(self.check("private-version")["phoneStatus"], "sent")
        self.assertEqual(self.connection.call_args.args[0], "ntfy.sh")
        method, path, raw, headers = client.request.call_args.args
        self.assertEqual((method, path, headers["Content-Type"]), ("POST", "/", "application/json"))
        payload = json.loads(raw)
        self.assertEqual(set(payload), {"topic", "title", "message"})
        self.assertEqual(payload["topic"], self.topic)
        for private in ["PrivateFolder", "private-package", "private-version", "ExampleApp", "release"]:
            self.assertNotIn(private, raw)
        client.close.assert_called_once()

    @patch("phone_alerts.send", autospec=True)
    def test_repeats_unavailable_checks_and_recurrence(self, send):
        self.check()
        send.assert_not_called()
        phone_alerts.configure(self.out, "enable")
        self.assertEqual(self.check()["phoneStatus"], "sent")
        self.check(None)
        self.assertEqual(self.check(commit="c")["phoneStatus"], "sent")
        send.assert_called_once_with(self.topic)
        self.check("3")
        self.check("1")
        self.check("3")
        self.assertEqual(send.call_count, 3)

    @patch("phone_alerts.send", autospec=True)
    def test_retry_does_not_duplicate_email_and_topic_stays_out_of_logs(self, send):
        (self.out / "email.json").write_text('{"sender":"from@example.org","recipient":"to@example.org"}')
        phone_alerts.configure(self.out, "enable")
        send.side_effect = [OSError(self.topic), None]
        with patch("builtins.print") as log:
            self.assertEqual(self.check()["phoneStatus"], "retry")
            self.assertNotIn(self.topic, str(log.call_args_list))
        self.assertEqual(self.check()["phoneStatus"], "sent")
        self.check()
        self.assertEqual(send.call_count, 2)
        self.mail.assert_called_once()

    @patch("phone_alerts.send", autospec=True)
    def test_disable_retires_topic_and_new_pairing_does_not_inherit_delivery(self, send):
        phone_alerts.configure(self.out, "enable")
        self.check()
        phone_alerts.configure(self.out, "disable")
        self.assertFalse(phone_alerts.settings(self.out))
        self.check()
        send.assert_called_once_with(self.topic)
        self.topic = phone_alerts.configure(self.out, "pair")["topic"]
        self.assertNotEqual(self.topic, send.call_args.args[0])
        phone_alerts.configure(self.out, "enable")
        self.check()
        self.assertEqual(send.call_count, 2)
        send.assert_called_with(self.topic)


if __name__ == "__main__":
    unittest.main()
