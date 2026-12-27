"""Explicit case schema setup. Importing this module never opens a database."""
import argparse
from contextlib import closing
import sqlite3

from dotenv import load_dotenv
from fastapi import HTTPException

from case_store import UNAVAILABLE, backend, mysql_cursor, unavailable


def init_sqlite():
    if backend() != "sqlite":
        unavailable("backend")
    with closing(sqlite3.connect("cases.db", timeout=1)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN")
        db.execute("""CREATE TABLE IF NOT EXISTS cases (
            id INTEGER PRIMARY KEY, title TEXT NOT NULL, error TEXT NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS case_resolutions (
            case_id INTEGER PRIMARY KEY REFERENCES cases(id),
            note TEXT NOT NULL, verified_at TEXT, match_key TEXT
        )""")
        db.execute("""CREATE INDEX IF NOT EXISTS case_match_index
            ON case_resolutions(match_key, verified_at DESC, case_id DESC)
            WHERE verified_at IS NOT NULL""")
        for table, fields in (("cases", ["id", "title", "error"]),
                              ("case_resolutions", ["case_id", "note", "verified_at", "match_key"])):
            cols = db.execute(f"PRAGMA table_info({table})").fetchall()
            expected = [(name, "INTEGER" if i == 0 else "TEXT", i == 0) for i, name in enumerate(fields)]
            if ([(c[1], c[2].upper(), c[5]) for c in cols] != expected
                    or any(bool(c[3]) != (c[1] in ("title", "error", "note")) for c in cols[1:])):
                unavailable("schema")
        fk = db.execute("PRAGMA foreign_key_list(case_resolutions)").fetchone()
        index = db.execute("PRAGMA index_xinfo(case_match_index)").fetchall()
        partial = db.execute("PRAGMA index_list(case_resolutions)").fetchall()
        if (not fk or fk[2:5] != ("cases", "case_id", "id") or fk[6] not in ("NO ACTION", "RESTRICT")
                or not any(r[1] == "case_match_index" and not r[2] and r[4] for r in partial)
                or [(r[2], r[3]) for r in index if r[5]] != [
                    ("match_key", 0), ("verified_at", 1), ("case_id", 1)]):
            unavailable("schema")


def check_mysql_schema(cursor):
    """Check existing tables too. CREATE IF NOT EXISTS does not validate their shape."""
    text = ("longtext", "utf8mb4_0900_bin", "NO")
    ident = ("bigint", None, "NO")
    tables = {
        "cases": {"id": ident, "title": text, "error": text},
        "case_resolutions": {"case_id": ident, "note": text,
                             "verified_at": ("varchar(32)", "ascii_bin", "YES"),
                             "match_key": ("longtext", "utf8mb4_0900_bin", "YES"),
                             "match_hash": ("char(64)", "ascii_bin", "YES")},
    }
    cursor.execute("""SELECT ENGINE AS storage_engine FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN ('cases', 'case_resolutions')""")
    if [r["storage_engine"] for r in cursor.fetchall()] != ["InnoDB", "InnoDB"]:
        unavailable("schema")
    for table, expected in tables.items():
        cursor.execute(f"SHOW FULL COLUMNS FROM {table}")
        cols = cursor.fetchall()
        if ({r["Field"]: (r["Type"], r["Collation"], r["Null"]) for r in cols} != expected
                or [r["Field"] for r in cols if r["Key"] == "PRI"] != [next(iter(expected))]
                or [r["Field"] for r in cols if "auto_increment" in r["Extra"]]
                != (["id"] if table == "cases" else [])):
            unavailable("schema")
    # A second unique key could redirect ON DUPLICATE KEY UPDATE to a different case.
    cursor.execute("SHOW INDEX FROM case_resolutions")
    indexes = cursor.fetchall()
    if any(not row["Non_unique"] and row["Key_name"] != "PRIMARY" for row in indexes):
        unavailable("schema")
    index = sorted((r for r in indexes if r["Key_name"] == "case_match_index"), key=lambda r: r["Seq_in_index"])
    if [(r["Column_name"], r["Collation"], r["Sub_part"]) for r in index] != [
            ("match_hash", "A", None), ("verified_at", "D", None), ("case_id", "D", None)]:
        unavailable("schema")
    cursor.execute("""SELECT 1 FROM information_schema.KEY_COLUMN_USAGE k
        JOIN information_schema.REFERENTIAL_CONSTRAINTS r
          ON r.CONSTRAINT_SCHEMA=k.CONSTRAINT_SCHEMA AND r.CONSTRAINT_NAME=k.CONSTRAINT_NAME
        WHERE k.TABLE_SCHEMA=DATABASE() AND k.TABLE_NAME='case_resolutions'
          AND k.COLUMN_NAME='case_id' AND k.REFERENCED_TABLE_SCHEMA=DATABASE()
          AND k.REFERENCED_TABLE_NAME='cases' AND k.REFERENCED_COLUMN_NAME='id'
          AND r.DELETE_RULE IN ('RESTRICT', 'NO ACTION')""")
    if not cursor.fetchone():
        unavailable("schema")


def init_mysql():
    with mysql_cursor(readonly=False) as cursor:
        cursor.execute("""CREATE TABLE IF NOT EXISTS cases (
            id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            title LONGTEXT NOT NULL, error LONGTEXT NOT NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin""")
        cursor.execute("""CREATE TABLE IF NOT EXISTS case_resolutions (
            case_id BIGINT NOT NULL PRIMARY KEY,
            note LONGTEXT NOT NULL,
            verified_at VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
            match_key LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NULL,
            match_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
            FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE RESTRICT,
            INDEX case_match_index (match_hash, verified_at DESC, case_id DESC)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin""")
        check_mysql_schema(cursor)


def main(auto):
    try:
        load_dotenv(override=False)
        if backend() == "sqlite":
            init_sqlite()
        elif auto:
            print("MySQL 记录表须手动初始化，已跳过自动建表。")
            return 0
        else:
            init_mysql()
    except (HTTPException, sqlite3.Error, OSError, ValueError):
        print(UNAVAILABLE)
        # The launcher can still serve non-case routes when the notebook is unavailable.
        return 0 if auto else 1
    print("排障记录与修复方法表已就绪")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--auto", action="store_true", help="仅自动初始化 SQLite")
    status = main(parser.parse_args().auto)
    if status:
        raise SystemExit(status)
