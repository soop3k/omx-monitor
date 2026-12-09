import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from monitor.access import Access, derive, preserve_login, save_config, validate_origin
from monitor.reply import ReplyError, reply_reason, validate_message


class AccessTest(unittest.TestCase):
    def test_public_requires_https_and_authentication(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "access.json"
            salt = bytes(range(16))
            password = "test-password-only"
            path.write_text(json.dumps({
                "origin": "https://omx.example.com", "username": "admin",
                "salt": salt.hex(), "digest": derive(password, salt).hex(),
            }))
            access = Access(path)
            headers = {"Host": "omx.example.com", "X-Forwarded-Proto": "https"}
            self.assertEqual(access.expected_origin(headers), "https://omx.example.com")
            self.assertFalse(access.authenticated(headers))
            headers["Authorization"] = "Basic " + base64.b64encode(("admin:" + password).encode()).decode()
            self.assertTrue(access.authenticated(headers))
            self.assertFalse(access.can_post(headers))
            headers["Origin"] = "https://omx.example.com"
            self.assertTrue(access.can_post(headers))
            headers["Origin"] = "https://other.example.com"
            self.assertFalse(access.can_post(headers))
            headers["X-Forwarded-Proto"] = "http"
            self.assertIsNone(access.expected_origin(headers))

    def test_passwordless_allowlist(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "access.json"
            path.write_text(json.dumps({
                "origin": "https://omx.example.com", "mode": "ip",
                "allowed_ips": ["203.0.113.10/32"],
            }))
            access = Access(path)
            headers = {"Host": "omx.example.com", "X-Forwarded-Proto": "https"}
            self.assertFalse(access.authenticated(headers))
            headers["X-OMX-Client-IP"] = "203.0.113.11"
            self.assertFalse(access.authenticated(headers))
            headers["X-OMX-Client-IP"] = "203.0.113.10"
            self.assertTrue(access.authenticated(headers))
            headers["Origin"] = "https://omx.example.com"
            self.assertTrue(access.can_post(headers))
            headers["X-Forwarded-Proto"] = "http"
            self.assertFalse(access.authenticated(headers))
            self.assertTrue(access.authenticated({"Host": "localhost:8765"}))

    def test_reinstall_preserves_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "access.json"
            self.assertFalse(preserve_login(path=path))
            salt = bytes(range(16))
            digest = derive("test-password-only", salt).hex()
            config = {
                "origin": "https://omx.example.com", "username": "admin",
                "salt": salt.hex(), "digest": digest,
            }
            save_config(config, path)
            before = path.read_bytes()
            self.assertTrue(preserve_login(path=path))
            self.assertTrue(preserve_login("https://omx.example.com", path))
            self.assertEqual(path.read_bytes(), before)
            self.assertTrue(preserve_login("https://new.example.com", path))
            self.assertEqual(json.loads(path.read_text())["digest"], digest)
            self.assertEqual(Access(path).origin, "https://new.example.com")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_legacy_ip_requires_password_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "access.json"
            save_config({
                "origin": "https://omx.example.com", "mode": "ip",
                "allowed_ips": ["203.0.113.10"],
            }, path)
            self.assertFalse(preserve_login(path=path))

    def test_origin_validation(self):
        with self.assertRaises(ValueError):
            validate_origin("http://omx.example.com")
        with self.assertRaises(ValueError):
            validate_origin("https://omx.example.com/path")

    def test_reply_eligibility(self):
        self.assertIsNotNone(reply_reason({"parent": "root"}))
        self.assertIsNotNone(reply_reason({"pid": 42, "path": "/tmp/log", "pane": "%1", "status": "working"}))
        self.assertIsNone(reply_reason({"pid": 42, "path": "/tmp/log", "pane": "%1", "status": "idle"}))
        self.assertEqual(validate_message("Continue implementation"), "Continue implementation")
        with self.assertRaises(ReplyError):
            validate_message("a\nb")
        with self.assertRaises(ReplyError):
            validate_message("\x1b")


if __name__ == "__main__":
    unittest.main()
