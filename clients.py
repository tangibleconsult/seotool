"""
Client logins: give each client their own username and password. A client sees only the sites you assign to them
(their reports, read-only) and nothing else: no settings, keys, leads, other clients or other sites.

Stored in DATA_DIR/users.json (0600). Passwords are hashed (PBKDF2-SHA256, 240,000 rounds); the app never stores or shows them.
Sign-in cookies are signed with the app secret and the user's password hash, so changing a password signs that client out.
Client logins need APP_PASSWORD set (the hosted app); without it the app is open to anyone who can reach it.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

_LOCK = threading.Lock()
ROUNDS = 240_000
USER_RE = re.compile(r"^[a-z0-9][a-z0-9._@-]{2,63}$")
COOKIE_DAYS = 30


def _path(data):
    return os.path.join(data, "users.json")


def load(data):
    try:
        with open(_path(data), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save(data, users):
    p = _path(data)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(users, f, indent=1)
    os.chmod(p + ".tmp", 0o600)
    os.replace(p + ".tmp", p)


def _hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), ROUNDS).hex()


def new_password():
    words = secrets.token_urlsafe(12).replace("-", "x").replace("_", "y")
    return words[:16]


def upsert(data, username, name="", sites=None, password=None):
    """Creates or updates a client. Returns the new password if one was set (shown once), else None."""
    username = (username or "").strip().lower()
    if not USER_RE.match(username):
        raise ValueError("Usernames are 3-64 characters: letters, numbers, dot, dash, underscore or @.")
    if username in ("admin", "owner"):
        raise ValueError("That username is reserved.")
    if password is not None and password and len(password) < 10:
        raise ValueError("Use a password of at least 10 characters (or leave it blank to generate one).")
    with _LOCK:
        users = load(data)
        u = users.get(username) or {"created": dt.datetime.now().isoformat(timespec="minutes")}
        u["name"] = (name or "").strip()[:80]
        if sites is not None:
            u["sites"] = sorted(set(sites))
        out = None
        if password is not None or "hash" not in u:
            out = password or new_password()
            u["salt"] = secrets.token_hex(16)
            u["hash"] = _hash(out, u["salt"])
        users[username] = u
        _save(data, users)
    return out


def delete(data, username):
    with _LOCK:
        users = load(data)
        users.pop(username, None)
        _save(data, users)


def check_password(data, username, pw):
    u = load(data).get((username or "").strip().lower())
    if not u or not pw:
        _hash("x" * 12, "00" * 16)  # same work either way
        return False
    return hmac.compare_digest(_hash(pw, u["salt"]), u["hash"])


def _sig(secret, username, exp, pw_hash):
    return hmac.new(secret.encode(), f"c1:{username}:{exp}:{pw_hash}".encode(), hashlib.sha256).hexdigest()


def make_cookie(data, secret, username):
    u = load(data)[username]
    exp = int(time.time()) + COOKIE_DAYS * 86400
    return f"c.{username}.{exp}.{_sig(secret, username, exp, u['hash'])}"


def from_cookie(data, secret, value):
    """Returns the client's record (with 'username') if the cookie is valid, else None."""
    m = re.fullmatch(r"c\.([a-z0-9._@-]+)\.(\d+)\.([0-9a-f]{64})", value or "")
    if not m:
        return None
    username, exp, sig = m.group(1), int(m.group(2)), m.group(3)
    if exp < time.time():
        return None
    u = load(data).get(username)
    if not u or not hmac.compare_digest(sig, _sig(secret, username, exp, u["hash"])):
        return None
    return {**u, "username": username}


def touch(data, username):
    with _LOCK:
        users = load(data)
        if username in users:
            users[username]["last_login"] = dt.datetime.now().isoformat(timespec="minutes")
            _save(data, users)
