"""Explicit HTTPS public origin, HTTP Basic authentication and CSRF checks."""

import argparse
import base64
import binascii
import getpass
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

CONFIG = Path.home() / ".config" / "omx-monitor" / "access.json"
ITERATIONS = 240_000


def validate_origin(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https" or not parsed.hostname or parsed.username
        or parsed.password or parsed.path not in ("", "/")
        or parsed.query or parsed.fragment
    ):
        raise ValueError("Use an HTTPS origin, for example https://omx.example.com")
    # Validate the optional port and canonicalize host casing.
    _ = parsed.port
    return "https://" + parsed.netloc.lower()


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)


class Access:
    def __init__(self, path=None):
        path = CONFIG if path is None else Path(path)
        self.origin = self.username = self.salt = self.digest = None
        self.networks = []
        self.public = False
        try:
            raw = path.read_text()
        except FileNotFoundError:
            return
        data = json.loads(raw)
        self.origin = validate_origin(data["origin"])
        if data.get("mode") == "public":
            self.public = True
            return
        if data.get("mode") == "ip":
            self.networks = [ipaddress.ip_network(value, strict=False) for value in data["allowed_ips"]]
            if not self.networks or any(network.prefixlen == 0 for network in self.networks):
                raise ValueError("A restricted IP allowlist is required")
            return
        self.username = data["username"]
        self.salt = bytes.fromhex(data["salt"])
        self.digest = bytes.fromhex(data["digest"])
        if not self.username or len(self.salt) != 16 or len(self.digest) != 32:
            raise ValueError("Invalid access configuration")

    def expected_origin(self, headers):
        host = headers.get("Host", "").lower()
        if headers.get("Sec-Fetch-Site") == "cross-site":
            return None
        if self.origin and host == urlsplit(self.origin).netloc:
            # The backend listens on loopback; the HTTPS proxy must set this header.
            return self.origin if headers.get("X-Forwarded-Proto") == "https" else None
        if host.split(":")[0] in {"127.0.0.1", "localhost"}:
            if headers.get("X-Forwarded-Host") or headers.get("X-Forwarded-Proto"):
                return None
            return "http://" + host
        return None

    def authenticated(self, headers):
        if self.public:
            return self.expected_origin(headers) is not None
        if not self.origin:
            return True
        if self.networks:
            origin = self.expected_origin(headers)
            if origin and origin.startswith("http://"):
                return True
            if origin != self.origin:
                return False
            try:
                # The loopback reverse proxy must overwrite this header with the peer IP.
                address = ipaddress.ip_address(headers.get("X-OMX-Client-IP", ""))
            except ValueError:
                return False
            return any(address in network for network in self.networks)
        auth = headers.get("Authorization", "")
        if not auth.startswith("Basic ") or len(auth) > 4096:
            return False
        try:
            username, password = base64.b64decode(auth[6:], validate=True).decode("utf-8").split(":", 1)
        except (ValueError, UnicodeError, binascii.Error):
            return False
        return hmac.compare_digest(username.encode(), self.username.encode()) and hmac.compare_digest(
            derive(password, self.salt), self.digest
        )

    def can_post(self, headers):
        origin = self.expected_origin(headers)
        return bool(origin and headers.get("Origin") == origin)


def configure():
    parser = argparse.ArgumentParser(description="Configure authenticated HTTPS access")
    parser.add_argument("origin")
    parser.add_argument("--username", default="admin")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--allow-ip", action="append", default=[], help="Passwordless access for trusted client IP/CIDR; repeatable")
    mode.add_argument("--no-auth", action="store_true", help="UNSAFE on public networks: allow all visitors to read logs and send agent messages")
    args = parser.parse_args()
    try:
        origin = validate_origin(args.origin)
    except ValueError as error:
        parser.error(str(error))
    if args.no_auth:
        data = {"origin": origin, "mode": "public"}
        print("WARNING: anyone who can reach the domain can read logs and send messages to agents. Use only behind a trusted network or authenticated proxy.")
    elif args.allow_ip:
        try:
            networks = [ipaddress.ip_network(value, strict=False) for value in args.allow_ip]
            if any(network.prefixlen == 0 for network in networks):
                raise ValueError("An unrestricted network is not allowed")
        except ValueError as error:
            parser.error(str(error))
        data = {"origin": origin, "mode": "ip", "allowed_ips": [str(network) for network in networks]}
    else:
        if not args.username or ":" in args.username:
            parser.error("Invalid username")
        password = getpass.getpass("Dashboard password (minimum 12 characters): ")
        if len(password) < 12 or password != getpass.getpass("Repeat password: "):
            parser.error("Passwords do not match or password is too short")
        salt = secrets.token_bytes(16)
        data = {
            "origin": origin, "username": args.username,
            "salt": salt.hex(), "digest": derive(password, salt).hex(),
        }
    CONFIG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = CONFIG.with_name("access." + secrets.token_hex(8) + ".tmp")
    try:
        with os.fdopen(os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
            json.dump(data, stream)
        temp.replace(CONFIG)
    finally:
        temp.unlink(missing_ok=True)
    print("Configured", origin, "- restart omx-monitor to apply.")


if __name__ == "__main__":
    configure()
