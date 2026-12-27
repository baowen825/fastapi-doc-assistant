"""Storage for the user-managed case notebook only. No connection at import time."""
from contextlib import closing, contextmanager
from datetime import datetime
import hashlib
import logging
import os
import re
import sqlite3

from dotenv import load_dotenv
from fastapi import HTTPException

UNAVAILABLE = "本机记录暂时不可用，请检查数据库是否已初始化。"
MYSQL_MATCHES = """
    SELECT case_id AS id, note, verified_at FROM case_resolutions
    WHERE match_hash = %s AND match_key = %s AND verified_at IS NOT NULL
    ORDER BY verified_at DESC, case_id DESC LIMIT 3
"""
SQLITE_MATCHES = """
    SELECT case_id AS id, note, verified_at FROM case_resolutions
    WHERE match_key = ? AND verified_at IS NOT NULL
    ORDER BY verified_at DESC, case_id DESC LIMIT 3
"""


def unavailable(code):
    # Never log a connection object, exception, SQL or user-supplied parameter.
    logging.getLogger(__name__).warning("cases.%s", code)
    raise HTTPException(503, UNAVAILABLE) from None


def backend():
    try:
        load_dotenv(override=False)
    except (OSError, ValueError):
        unavailable("config")
    name = os.getenv("CASES_BACKEND", "sqlite")
    if name not in ("sqlite", "mysql"):
        unavailable("config")
    return name


def mysql_options():
    if backend() != "mysql":
        unavailable("backend")
    host = os.getenv("CASES_MYSQL_HOST", "127.0.0.1").strip()
    database_name = os.getenv("CASES_MYSQL_DATABASE", "assistant_cases").strip()
    user = os.getenv("CASES_MYSQL_USER", "").strip()
    password = os.getenv("CASES_MYSQL_PASSWORD", "")
    port = os.getenv("CASES_MYSQL_PORT", "3306")
    if (not host or not database_name or not user or user.lower() == "root" or not password.strip()
            or not isinstance(port, str) or not re.fullmatch(r"[0-9]{1,5}", port)
            or not 1 <= int(port) <= 65535):
        unavailable("config")
    return dict(host=host, port=int(port), user=user, password=password, database=database_name,
                charset="utf8mb4", autocommit=False, ssl_disabled=True,
                connect_timeout=2, read_timeout=3, write_timeout=3)


def match_hash(key):
    return None if key is None else hashlib.sha256(key.encode("utf-8")).hexdigest()


def validate_timestamp(value):
    if value is None:
        return
    # Exactly the two UTC representations produced by datetime.isoformat(timespec="auto").
    if (not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.(?!000000\+)\d{6})?\+00:00", value, re.ASCII)
            or datetime.fromisoformat(value).isoformat() != value):
        raise ValueError("verified_at")


@contextmanager
def database(*, readonly=True):
    """Legacy SQLite-only connection, including its no-create guarantee."""
    if backend() != "sqlite":
        unavailable("backend")
    uri = "file:cases.db?mode=" + ("ro" if readonly else "rw")
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            if readonly:
                db.execute("PRAGMA query_only = ON")
            yield db
    except sqlite3.Error:
        unavailable("sqlite")


@contextmanager
def mysql_cursor(*, readonly=True, read_timeout=3, write_timeout=3):
    options = mysql_options()
    options.update(read_timeout=read_timeout, write_timeout=write_timeout)
    try:
        import pymysql
        db = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **options)
    except Exception:
        unavailable("connect")
    try:
        with closing(db), db.cursor() as cursor:
            try:
                cursor.execute("SET SESSION innodb_lock_wait_timeout = 2")
                cursor.execute("SET SESSION lock_wait_timeout = 2")
                cursor.execute("SELECT @@SESSION.sql_mode AS modes")
                modes = (cursor.fetchone() or {}).get("modes", "")
                if "STRICT_TRANS_TABLES" not in modes.split(","):
                    unavailable("sql_mode")
                cursor.execute("START TRANSACTION READ ONLY" if readonly else "START TRANSACTION")
                yield cursor
                db.commit()
            except BaseException:
                db.rollback()
                raise
    except (pymysql.MySQLError, OSError, ValueError, OverflowError):
        unavailable("mysql")


class CaseStore:
    def __init__(self, cursor, mysql):
        self.cursor = cursor
        self.mysql = mysql

    def execute(self, sql, args):
        # Only static SQL templates use '?' markers. Bind data separately on both drivers.
        self.cursor.execute(sql.replace("?", "%s") if self.mysql else sql, args)
        return self.cursor

    def matches(self, key):
        if self.mysql:
            self.cursor.execute(MYSQL_MATCHES, (match_hash(key), key))
        else:
            self.cursor.execute(SQLITE_MATCHES, (key,))
        return self.cursor.fetchall()

    def error_for_update(self, case_id):
        if self.mysql:
            self.cursor.execute("SELECT id FROM cases WHERE id = %s FOR UPDATE", (case_id,))
            if self.cursor.fetchone() is None:
                return None
        return self.execute("SELECT error FROM cases WHERE id = ?", (case_id,)).fetchone()

    def save_resolution(self, case_id, note, verified_at, key):
        try:
            validate_timestamp(verified_at)
        except ValueError:
            unavailable("timestamp")
        args = (case_id, note, verified_at, key)
        if self.mysql:
            self.cursor.execute("""
                INSERT INTO case_resolutions (case_id, note, verified_at, match_key, match_hash)
                VALUES (%s, %s, %s, %s, %s) AS new
                ON DUPLICATE KEY UPDATE note = new.note, verified_at = new.verified_at,
                    match_key = new.match_key, match_hash = new.match_hash
            """, (*args, match_hash(key)))
        else:
            self.cursor.execute("""
                INSERT INTO case_resolutions (case_id, note, verified_at, match_key)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(case_id) DO UPDATE SET
                    note = excluded.note, verified_at = excluded.verified_at, match_key = excluded.match_key
            """, args)


@contextmanager
def records(*, readonly=True):
    if backend() == "mysql":
        with mysql_cursor(readonly=readonly) as cursor:
            yield CaseStore(cursor, True)
    else:
        with database(readonly=readonly) as db:
            yield CaseStore(db.cursor(), False)
