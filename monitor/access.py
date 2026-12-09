"""Password authentication and HTTPS origin validation."""

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

CONFIG = Path.home() / ".config" / "omx-monitor" / "access.json"
ITERATIONS = 240_000
MIN_PASSWORD_LENGTH = 12


def validate_origin(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Enter an HTTPS origin, e.g. https://omx.example.com")
    _ = parsed.port
    return "https://" + parsed.netloc.lower()


def derive(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)


def read_config(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid JSON in {path}. Back up this file and run the installer again.") from error
    if not isinstance(data, dict):
        raise ValueError(f"Invalid login configuration in {path}. Back up this file and run the installer again.")
    return data


def save_config(data: dict, path: Path | None = None) -> None:
    path = CONFIG if path is None else Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name("access." + secrets.token_hex(8) + ".tmp")
    try:
        with os.fdopen(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
            json.dump(data, stream, indent=2)
            stream.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


class Access:
    """Load credentials once at server startup."""

    def __init__(self, path: Path | None = None):
        data = read_config(CONFIG if path is None else Path(path))
        self.origin = None
        self.username = None
        self.salt = None
        self.digest = None
        if not data:
            return

        if not {"origin", "username", "salt", "digest"} <= data.keys():
            raise ValueError("Login not configured. Run scripts/install-service.sh.")

        self.origin = validate_origin(data["origin"])
        self.username = data["username"]
        self.salt = bytes.fromhex(data["salt"])
        self.digest = bytes.fromhex(data["digest"])
        if not isinstance(self.username, str) or not self.username or len(self.salt) != 16 or len(self.digest) != 32:
            raise ValueError("Invalid login configuration")

    def expected_origin(self, headers) -> str | None:
        if headers.get("Sec-Fetch-Site") == "cross-site":
            return None

        host = headers.get("Host", "").lower()
        if self.origin and host == urlsplit(self.origin).netloc:
            return self.origin if headers.get("X-Forwarded-Proto") == "https" else None

        # Direct local access only; never treat proxied requests as localhost.
        if host.split(":")[0] in {"localhost", "127.0.0.1"}:
            if not headers.get("X-Forwarded-Host") and not headers.get("X-Forwarded-Proto"):
                return "http://" + host
        return None

    def authenticated(self, headers) -> bool:
        if not self.expected_origin(headers):
            return False
        if not self.origin:
            return True  # Local development only; no public origin configured.

        authorization = headers.get("Authorization", "")
        if not authorization.startswith("Basic ") or len(authorization) > 4096:
            return False
        try:
            decoded = base64.b64decode(authorization[6:], validate=True).decode("utf-8")
            username, password = decoded.split(":", 1)
        except (ValueError, UnicodeError):
            return False

        return (
            hmac.compare_digest(username.encode(), self.username.encode())
            and hmac.compare_digest(derive(password, self.salt), self.digest)
        )

    def can_post(self, headers) -> bool:
        origin = self.expected_origin(headers)
        return bool(origin and headers.get("Origin") == origin)


def preserve_login(origin: str | None = None, path: Path | None = None) -> bool:
    """Reuse the saved password, changing only the domain if requested."""
    path = CONFIG if path is None else Path(path)
    data = read_config(path)
    if not {"username", "salt", "digest"} <= data.keys():
        return False

    access = Access(path)
    if origin and validate_origin(origin) != access.origin:
        data["origin"] = validate_origin(origin)
        save_config(data, path)
    return True


def request_password() -> str:
    password = getpass.getpass(f"Admin password (minimum {MIN_PASSWORD_LENGTH} characters): ")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError("Password is too short")
    if password != getpass.getpass("Repeat password: "):
        raise ValueError("Passwords do not match")
    return password


def configure() -> None:
    parser = argparse.ArgumentParser(description="Configure dashboard login")
    parser.add_argument("origin", nargs="?", help="Public HTTPS URL")
    parser.add_argument("--ensure", action="store_true", help="Keep existing credentials")
    args = parser.parse_args()

    try:
        if args.ensure and preserve_login(args.origin):
            print("Existing dashboard login preserved.")
            return

        data = read_config(CONFIG)
        origin = args.origin or data.get("origin") or input("Public HTTPS URL: ").strip()
        origin = validate_origin(origin)
        salt = secrets.token_bytes(16)
        password = request_password()

        save_config({
            "origin": origin,
            "username": "admin",
            "salt": salt.hex(),
            "digest": derive(password, salt).hex(),
        })
        print("Dashboard login saved.")
    except (ValueError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    configure()
