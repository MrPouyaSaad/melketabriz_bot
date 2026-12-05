"""Staging-only, operator-issued phone challenges; never sends SMS."""

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from starlette.concurrency import run_in_threadpool


PHONE = "09000000000"
PROPERTY_CODE = "990000001"
STATE = Path("/var/lib/advisor24-staging/phone-challenges.sqlite3")


def enabled():
    return (
        os.getenv("ADVISOR24_STAGING_PHONE_ENABLED") == "1"
        and os.getenv("BOT_ENVIRONMENT") == "staging"
        and os.getenv("WEB_HOST") == "127.0.0.1"
        and os.getenv("DATABASE_URL")
        == "postgresql+psycopg://advisor24_staging@127.0.0.1:55432/advisor24_staging"
    )


def _connect():
    if not enabled():
        raise RuntimeError("Staging phone verification is disabled")
    STATE.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(STATE)
    db.execute("""CREATE TABLE IF NOT EXISTS challenges (
        reference TEXT PRIMARY KEY, digest TEXT NOT NULL, salt TEXT NOT NULL,
        expires INTEGER NOT NULL, remaining INTEGER NOT NULL, phone TEXT NOT NULL
    )""")
    return db


def _digest(code, salt):
    return hashlib.pbkdf2_hmac("sha256", code.encode(), bytes.fromhex(salt), 120000).hex()


def issue(reference, phone=PHONE):
    if not re.fullmatch(r"[a-f0-9]{32}", reference):
        raise ValueError("Invalid conversation reference")
    if not re.fullmatch(r"09000000[0-9]{3}", phone):
        raise ValueError("Invalid synthetic phone")
    code = f"{secrets.randbelow(10**8):08d}"
    salt = secrets.token_hex(16)
    with closing(_connect()) as db, db:
        db.execute("DELETE FROM challenges WHERE expires <= ?", (int(time.time()),))
        db.execute("INSERT OR REPLACE INTO challenges VALUES (?, ?, ?, ?, 5, ?)",
                   (reference, _digest(code, salt), salt, int(time.time()) + 600, phone))
    return code


def consume(reference, code):
    if not re.fullmatch(r"[0-9]{8}", code):
        return None
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT digest,salt,phone FROM challenges WHERE reference=? AND expires>? AND remaining>0",
                         (reference, int(time.time()))).fetchone()
        if row is None:
            return None
        if not hmac.compare_digest(row[0], _digest(code, row[1])):
            db.execute("UPDATE challenges SET remaining=remaining-1 WHERE reference=?", (reference,))
            return None
        db.execute("DELETE FROM challenges WHERE reference=?", (reference,))
        return row[2]


async def verify(reference, code):
    return await run_in_threadpool(consume, reference, code)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Issue a single-use Staging code (no SMS).")
    parser.add_argument("reference")
    parser.add_argument("--phone", default=PHONE)
    args = parser.parse_args()
    print(issue(args.reference, args.phone))
