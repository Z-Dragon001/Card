from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path


SESSION_COOKIE = "card_audit_session"
SESSION_TTL_SECONDS = 12 * 60 * 60
PASSWORD_ITERATIONS = 310_000
DEFAULT_USERNAME = "root"
DEFAULT_PASSWORD = "123456"


def request_session_token(request) -> str | None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        return token
    authorization = request.headers.get("authorization", "")
    scheme, separator, value = authorization.partition(" ")
    if separator and scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return None


class AuthStore:
    """Persist the administrator credential and the key used to sign sessions."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_credentials (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    username TEXT NOT NULL,
                    password_salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    iterations INTEGER NOT NULL,
                    session_secret BLOB NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1
                )
                """
            )
            row = connection.execute(
                "SELECT id FROM auth_credentials WHERE id = 1"
            ).fetchone()
            if row is None:
                salt = os.urandom(16)
                password_hash = self._hash_password(DEFAULT_PASSWORD, salt, PASSWORD_ITERATIONS)
                connection.execute(
                    """
                    INSERT OR IGNORE INTO auth_credentials
                        (id, username, password_salt, password_hash, iterations, session_secret)
                    VALUES (1, ?, ?, ?, ?, ?)
                    """,
                    (DEFAULT_USERNAME, salt, password_hash, PASSWORD_ITERATIONS, os.urandom(32)),
                )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @staticmethod
    def _hash_password(password: str, salt: bytes, iterations: int) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)

    def _credentials(self) -> tuple:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                """
                SELECT username, password_salt, password_hash, iterations, session_secret, version
                FROM auth_credentials WHERE id = 1
                """
            ).fetchone()
        if row is None:
            raise RuntimeError("认证凭据存储未初始化")
        return row

    def verify_password(self, username: str, password: str) -> bool:
        row = self._credentials()
        username_matches = hmac.compare_digest(username.encode(), row[0].encode())
        candidate = self._hash_password(password, row[1], row[3])
        password_matches = hmac.compare_digest(candidate, row[2])
        return username_matches and password_matches

    def change_password(self, current_password: str, new_password: str) -> bool:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT password_salt, password_hash, iterations FROM auth_credentials WHERE id = 1"
            ).fetchone()
            if row is None:
                connection.rollback()
                raise RuntimeError("认证凭据存储未初始化")
            candidate = self._hash_password(current_password, row[0], row[2])
            if not hmac.compare_digest(candidate, row[1]):
                connection.rollback()
                return False
            salt = os.urandom(16)
            password_hash = self._hash_password(new_password, salt, PASSWORD_ITERATIONS)
            connection.execute(
                """
                UPDATE auth_credentials
                SET password_salt = ?, password_hash = ?, iterations = ?, version = version + 1
                WHERE id = 1
                """,
                (salt, password_hash, PASSWORD_ITERATIONS),
            )
            connection.commit()
        return True

    def session_signing_key_and_version(self) -> tuple[bytes, int]:
        row = self._credentials()
        return row[4], row[5]


class AuthService:
    def __init__(self, store: AuthStore):
        self.store = store

    def verify_password(self, username: str, password: str) -> bool:
        return self.store.verify_password(username, password)

    def issue_session(self) -> str:
        signing_key, version = self.store.session_signing_key_and_version()
        payload = json.dumps(
            {"username": DEFAULT_USERNAME, "version": version, "expires": int(time.time()) + SESSION_TTL_SECONDS},
            separators=(",", ":"),
        ).encode("utf-8")
        encoded_payload = base64.urlsafe_b64encode(payload).rstrip(b"=")
        signature = hmac.new(signing_key, encoded_payload, hashlib.sha256).digest()
        encoded_signature = base64.urlsafe_b64encode(signature).rstrip(b"=")
        return f"{encoded_payload.decode('ascii')}.{encoded_signature.decode('ascii')}"

    def is_authenticated(self, token: str | None) -> bool:
        if not token or "." not in token:
            return False
        try:
            encoded_payload, encoded_signature = token.split(".", 1)
            signing_key, version = self.store.session_signing_key_and_version()
            signature = base64.urlsafe_b64decode(encoded_signature + "=" * (-len(encoded_signature) % 4))
            expected = hmac.new(signing_key, encoded_payload.encode("ascii"), hashlib.sha256).digest()
            if not hmac.compare_digest(signature, expected):
                return False
            payload_bytes = base64.urlsafe_b64decode(encoded_payload + "=" * (-len(encoded_payload) % 4))
            payload = json.loads(payload_bytes.decode("utf-8"))
            return (
                payload.get("username") == DEFAULT_USERNAME
                and payload.get("version") == version
                and isinstance(payload.get("expires"), int)
                and payload["expires"] > int(time.time())
            )
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError, TypeError, KeyError):
            return False

    def change_password(self, current_password: str, new_password: str) -> bool:
        return self.store.change_password(current_password, new_password)
