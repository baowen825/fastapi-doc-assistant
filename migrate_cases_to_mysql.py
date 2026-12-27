"""One-way, offline case migration. Stop both writers before running this command."""
import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
from pathlib import Path
import sqlite3

from fastapi import HTTPException

from case_store import MYSQL_MATCHES, SQLITE_MATCHES, match_hash, mysql_cursor, validate_timestamp
from init_db import check_mysql_schema

WARNING = "SQLite 与 MySQL 为二选一后端，不会自动同步；正式启用 MySQL 并写入新数据后，切回 SQLite 只会看到旧快照，请勿来回切换。"
INSERT_CASE = "INSERT INTO cases (id, title, error) VALUES (%s, %s, %s)"
INSERT_NOTE = """INSERT INTO case_resolutions (case_id, note, verified_at, match_key, match_hash)
    VALUES (%s, %s, %s, %s, %s)"""
ORPHANS = """SELECT 1 FROM case_resolutions r LEFT JOIN cases c ON c.id = r.case_id
             WHERE c.id IS NULL LIMIT 1"""
LOCK_SQL = "SELECT GET_LOCK(CONCAT('cases_migrate:', LEFT(SHA2(DATABASE(), 256), 16)), 0) AS acquired"


class MigrationError(Exception):
    """Only fixed, public categories, never driver error text or record values."""


def fingerprint(path):
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal", "-shm")):
        raise MigrationError("存在 SQLite 旁文件，请先干净关闭源进程")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


@dataclass
class Snapshot:
    cases: list
    resolutions: list
    matches: dict

    @property
    def max_id(self):
        return self.cases[-1][0] if self.cases else 0

    def inserts(self):
        for row in self.cases:
            yield INSERT_CASE, row
        for row in self.resolutions:
            yield INSERT_NOTE, row


def read_snapshot(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise MigrationError("源库完整性检查失败")
    cases = db.execute("SELECT id, title, error FROM cases ORDER BY id").fetchall()
    ids = set()
    for case_id, title, error in cases:
        if (type(case_id) is not int or not 1 <= case_id < 2**63 - 1 or case_id in ids
                or not isinstance(title, str) or not isinstance(error, str)):
            raise MigrationError("源记录 ID 或字段不合法")
        ids.add(case_id)
    snapshot = Snapshot(cases, [], {})
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='case_resolutions'").fetchone():
        return snapshot
    if db.execute(ORPHANS).fetchone():
        raise MigrationError("源库存在孤儿记录")
    seen = set()
    for row in db.execute("SELECT case_id, note, verified_at, match_key FROM case_resolutions ORDER BY case_id"):
        case_id, note, stamp, key = row
        if (type(case_id) is not int or case_id not in ids or case_id in seen or not isinstance(note, str)
                or (key is not None and not isinstance(key, str))):
            raise MigrationError("源笔记 ID 或字段不合法")
        seen.add(case_id)
        try:
            validate_timestamp(stamp)
        except ValueError:
            raise MigrationError("verified_at 格式或日期不合法") from None
        snapshot.resolutions.append((*row, match_hash(key)))
        if key is not None and key not in snapshot.matches:
            snapshot.matches[key] = db.execute(SQLITE_MATCHES, (key,)).fetchall()
    return snapshot


@contextmanager
def source_snapshot(path):
    path = Path(path).resolve(strict=True)
    before = fingerprint(path)

    def unchanged():
        if fingerprint(path) != before:
            raise MigrationError("源文件已变化")

    try:
        # A stopped, sidecar-free source only. No journaling or checkpointing.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA query_only = ON")
            snapshot = read_snapshot(db)
        unchanged()
        yield snapshot, unchanged
    finally:
        unchanged()


def preflight(cursor, snapshot):
    check_mysql_schema(cursor)
    for table in ("cases", "case_resolutions"):
        cursor.execute(f"SELECT 1 FROM {table} LIMIT 1")
        if cursor.fetchone():
            raise MigrationError("目标表非空")
    cursor.execute("SELECT @@max_allowed_packet AS packet_limit")
    limit = cursor.fetchone()["packet_limit"]
    # Use the actual driver's escaping and character encoding. Include command byte.
    for sql, args in snapshot.inserts():
        if len(cursor.mogrify(sql, args).encode("utf-8")) + 1 > limit:
            raise MigrationError("单行超出 max_allowed_packet")


def verify(cursor, snapshot):
    for table, fields, rows in (
        ("cases", "id, title, error", snapshot.cases),
        ("case_resolutions", "case_id, note, verified_at, match_key, match_hash", snapshot.resolutions),
    ):
        cursor.execute(f"SELECT {fields} FROM {table} ORDER BY 1")
        actual = cursor.fetchall()
        if len(actual) != len(rows) or any(tuple(a.values()) != b for a, b in zip(actual, rows)):
            raise MigrationError("行数或字段核对失败")
    cursor.execute(ORPHANS)
    if cursor.fetchone():
        raise MigrationError("目标存在孤儿记录")
    for key, expected in snapshot.matches.items():
        cursor.execute(MYSQL_MATCHES, (match_hash(key), key))
        if [tuple(row.values()) for row in cursor.fetchall()] != expected:
            raise MigrationError("匹配结果核对失败")


def migrate(source, *, apply=False):
    committed = False
    try:
        with source_snapshot(source) as (snapshot, unchanged):
            counts = len(snapshot.cases), len(snapshot.resolutions), len(snapshot.matches)
            with mysql_cursor(readonly=not apply, read_timeout=30, write_timeout=30) as cursor:
                if apply:
                    # The advisory lock is released on connection close, after commit/rollback.
                    cursor.execute(LOCK_SQL)
                    if cursor.fetchone()["acquired"] != 1:
                        raise MigrationError("已有迁移任务")
                preflight(cursor, snapshot)
                if not apply:
                    return counts
                for sql, args in snapshot.inserts():
                    cursor.execute(sql, args)
                verify(cursor, snapshot)
                unchanged()
            committed = True
            # Explicit positive IDs advance InnoDB's counter. Never ALTER a live transaction.
            with mysql_cursor(read_timeout=30, write_timeout=30) as cursor:
                verify(cursor, snapshot)
                cursor.execute("SET SESSION information_schema_stats_expiry = 0")
                cursor.execute("""SELECT AUTO_INCREMENT AS next_id FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='cases'""")
                if (cursor.fetchone()["next_id"] or 0) <= snapshot.max_id:
                    raise MigrationError("自增序号异常")
            return counts
    except (HTTPException, MigrationError, OSError, ValueError):
        # The source's final fingerprint check runs when source_snapshot exits.
        if committed:
            raise MigrationError("已提交但复核失败，请停写检查目标，勿重复导入") from None
        raise


def main(argv=None):
    print(WARNING)
    parser = argparse.ArgumentParser(description="先停写，迁移到已初始化的空 MySQL 记录库")
    parser.add_argument("--source", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        cases, notes, keys = migrate(args.source, apply=args.apply)
    except MigrationError as exc:
        print("迁移停止，" + str(exc))
        return 1
    except (sqlite3.Error, OSError, ValueError):
        print("迁移停止，源文件或源表检查失败。")
        return 1
    except HTTPException:
        print("迁移停止，目标库配置、连接或操作失败。请先核对目标状态，勿盲目重试。")
        return 1
    stage = "迁移并复核完成" if args.apply else "只读预检通过"
    print(f"{stage}，记录 {cases}，笔记 {notes}，匹配键 {keys}。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
