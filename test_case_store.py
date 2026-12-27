"""Case notebook contracts. Real MySQL tests require an explicitly disposable empty schema."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import unquote, urlsplit

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

import case_history
from case_history import match_key
import case_store as store
from init_db import init_mysql, init_sqlite
from main import app
import migrate_cases_to_mysql as migration

HERE = Path(__file__).resolve().parent
ORDER = {"loc": ["path", "order_Id"], "type": "int_parsing"}
ITEM = {"loc": ["body", "标签🌱", 2], "type": "missing"}
STAMP = "2026-02-28T00:00:00+00:00"
MYSQL_VARS = {
    "CASES_BACKEND": "mysql", "CASES_MYSQL_USER": "CANARY_USER", "CASES_MYSQL_PASSWORD": "CANARY_PASSWORD",
    "CASES_MYSQL_HOST": "CANARY_HOST", "CASES_MYSQL_DATABASE": "CANARY_DB", "CASES_MYSQL_PORT": "3306",
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    for name, value in MYSQL_VARS.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def mysql(monkeypatch):
    raw = os.getenv("CASES_TEST_MYSQL_DSN")
    if raw is None:
        pytest.skip("未提供 CASES_TEST_MYSQL_DSN，未运行真实 MySQL 8.4 验收")
    try:
        url = urlsplit(raw)
        name = unquote(url.path.removeprefix("/"))
        port = url.port if url.port is not None else 3306
        valid = (url.scheme in ("mysql", "mysql+pymysql") and not url.query and not url.fragment
                 and url.hostname and url.username and url.password
                 and re.fullmatch(r"cases_test_[a-zA-Z0-9_]+", name))
    except ValueError:
        valid = False
    if not valid:
        pytest.fail("测试 DSN 必须指向 cases_test_ 开头的专用空库", pytrace=False)
    for key, value in dict(HOST=url.hostname, PORT=str(port), USER=unquote(url.username),
                           PASSWORD=unquote(url.password), DATABASE=name).items():
        monkeypatch.setenv("CASES_MYSQL_" + key, value)
    with store.mysql_cursor() as cur:
        cur.execute("SHOW TABLES")
        if cur.fetchall():
            pytest.fail("测试库非空，拒绝操作", pytrace=False)
    try:
        init_mysql()
        yield
    finally:
        # Only our two known tables in a schema verified empty before this test.
        with store.mysql_cursor(readonly=False) as cur:
            cur.execute("DROP TABLE IF EXISTS case_resolutions")
            cur.execute("DROP TABLE IF EXISTS cases")


@pytest.fixture(params=["sqlite", "mysql"])
def api(request, monkeypatch):
    if request.param == "mysql":
        request.getfixturevalue("mysql")
        init_mysql()  # idempotent
    else:
        monkeypatch.setenv("CASES_BACKEND", "sqlite")
        init_sqlite()
        init_sqlite()
    return TestClient(app)


def create(client, *fields, error=None):
    error = error if error is not None else json.dumps({"detail": fields}, ensure_ascii=False)
    body = {"title": "病例🌱", "error": error}
    res = client.post("/cases", json=body)
    assert res.status_code == 200
    n = res.json()["id"]
    assert type(n) is int and res.json() == {"id": n, **body}
    assert client.get(f"/cases/{n}").json() == res.json()
    return n


def save(client, n, verified=True, note="通过🌱"):
    res = client.put(f"/cases/{n}/resolution", json={"note": note, "verified": verified})
    assert res.status_code == 200
    item = res.json()
    assert set(item) == {"id", "note", "verified_at"}
    assert item["id"] == n and item["note"] == note.strip()
    assert bool(item["verified_at"]) == verified
    store.validate_timestamp(item["verified_at"])
    return item


def matches(client, *fields):
    res = client.post("/cases/matches", json={"detail": fields})
    assert res.status_code == 200
    return res.json()["items"]


def test_case_lifecycle(api):
    a = create(api, ORDER)
    b = create(api, error="旧记录🌱")
    c = create(api, ITEM)
    assert matches(api, ORDER) == []
    assert save(api, a, False)["verified_at"] is None
    first = save(api, a, note="  已复测🌱  ")
    assert matches(api, ORDER) == [first]
    save(api, a, False)
    assert not matches(api, ORDER)
    last = save(api, a, note="重新确认")
    save(api, b)
    assert matches(api, ORDER) == [last]
    page = api.get("/cases?limit=2").json()
    assert [r["id"] for r in page["items"]] == [c, b] and page["next_before"] == b
    assert page["items"][1]["detail"] == [] and page["items"][0]["note"] == ""
    assert api.get(f"/cases?before={b}&case_id={b}").json() == {"items": [], "next_before": None}
    assert api.get(f"/cases?before={b}&case_id={a}").json() == {
        "items": [{**last, "title": "病例🌱", "detail": [ORDER]}], "next_before": None}
    assert api.get("/cases/999").status_code == 404
    assert api.put("/cases/999/resolution", json={"verified": True, "note": "x"}).status_code == 404
    for path in ("/cases/0", f"/cases/{2**63}", "/cases?limit=51", "/cases?before=0"):
        assert api.get(path).status_code == 422
    assert api.put(f"/cases/{a}/resolution", json={"verified": 1, "note": "x"}).status_code == 422


def test_match_is_complete_typed_multiset(api):
    long = {"loc": ["body", "长" * 13000], "type": "missing"}
    original = [ORDER, ITEM, ITEM, long]
    item = save(api, create(api, *original))
    assert matches(api, *reversed(original)) == [item]
    assert r"\ud83c" in match_key(original)
    assert not matches(api, ORDER, ITEM, long)
    assert not matches(api, ORDER, ITEM, {**ITEM, "loc": ["body", "标签🌱", "2"]}, long)
    assert not matches(api, {**ORDER, "loc": ["path", "order_id"]}, ITEM, ITEM, long)
    assert not matches(api, ORDER, ITEM, ITEM, {**long, "loc": ["body", "长" * 13000 + "a"]})


def test_latest_three_by_utc_time_then_id(api):
    class Clock:
        @staticmethod
        def now(tz):
            return datetime.fromisoformat(stamp)

    expected = []
    for part in (".999999", "", ".000001", ".000001", ".000001"):
        stamp = STAMP.replace("+", part + "+")
        with patch.object(case_history, "datetime", Clock):
            expected.append(save(api, create(api, ORDER)))
        assert expected[-1]["verified_at"] == stamp
    assert matches(api, ORDER) == [expected[0], expected[4], expected[3]]


def test_parallel_requests_isolate_connections(api):
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(lambda _: create(api, ORDER), range(4)))
        assert len(set(ids)) == 4
        list(pool.map(lambda n: save(api, ids[0], n % 2 == 0, str(n)), ids))
    row = api.get(f"/cases?case_id={ids[0]}").json()["items"][0]
    assert bool(row["verified_at"]) == (int(row["note"]) % 2 == 0)
    assert len(matches(api, ORDER)) == int(bool(row["verified_at"]))


@pytest.mark.parametrize("var, value", [
    ("BACKEND", ""), ("BACKEND", " "), ("BACKEND", "postgres"),
    ("MYSQL_PORT", "0"), ("MYSQL_PORT", "65536"), ("MYSQL_PORT", "3.5"),
    ("MYSQL_PORT", "True"), ("MYSQL_PORT", " 3306"), ("MYSQL_PORT", "bad"),
    ("MYSQL_USER", " ROOT "), ("MYSQL_USER", ""), ("MYSQL_PASSWORD", "  "),
    ("MYSQL_HOST", ""), ("MYSQL_DATABASE", ""),
])
def test_bad_settings_fail_closed(monkeypatch, caplog, var, value):
    monkeypatch.setenv("CASES_" + var, value)
    driver = MagicMock()
    with patch.dict(sys.modules, pymysql=driver):
        res = TestClient(app).get("/cases")
    assert res.status_code == 503 and res.json() == {"detail": store.UNAVAILABLE}
    driver.connect.assert_not_called()
    assert "CANARY" not in caplog.text and not Path("cases.db").exists()


@pytest.mark.parametrize("missing", [True, False])
def test_missing_driver_or_auth_error(missing, caplog):
    driver = MagicMock()
    driver.connect.side_effect = OSError("CANARY_HOST CANARY_USER CANARY_PASSWORD")
    with patch.dict(sys.modules, pymysql=None if missing else driver):
        client = TestClient(app)
        res = client.post("/cases", json={"title": "CANARY", "error": "CANARY"})
        assert client.get("/health").status_code == 200
    assert res.status_code == 503 and res.json() == {"detail": store.UNAVAILABLE}
    assert "CANARY" not in caplog.text
    if not missing:
        assert driver.connect.call_count == 1
    with pytest.raises(HTTPException) as exc:
        with case_history.database():
            pytest.fail()
    assert exc.value.status_code == 503 and not Path("cases.db").exists()


def test_default_backend_and_port(monkeypatch):
    monkeypatch.delenv("CASES_BACKEND")
    assert store.backend() == "sqlite"
    monkeypatch.setenv("CASES_BACKEND", "mysql")
    for name in ("HOST", "PORT", "DATABASE"):
        monkeypatch.delenv("CASES_MYSQL_" + name)
    options = store.mysql_options()
    assert (options["host"], options["port"], options["database"]) == ("127.0.0.1", 3306, "assistant_cases")
    assert options["ssl_disabled"] and not options["autocommit"]
    assert [options[k + "_timeout"] for k in ("connect", "read", "write")] == [2, 3, 3]


def test_auto_uses_dotenv_without_connecting(tmp_path):
    for script in ("init_db.py", "case_store.py"):
        shutil.copyfile(HERE / script, tmp_path / script)
    Path(".env").write_text("CASES_BACKEND=mysql\n", encoding="utf8")
    env = {k: v for k, v in os.environ.items() if k not in MYSQL_VARS and k != "PYTHON_DOTENV_DISABLED"}
    cmd = [sys.executable, "-B", "init_db.py", "--auto"]
    subprocess.run(cmd, env=env, check=True)
    assert not Path("cases.db").exists()
    subprocess.run(cmd, env={**env, "PYTHON_DOTENV_DISABLED": "1"}, check=True)
    assert Path("cases.db").exists()


def test_bad_sqlite_schema_rejected_without_partial_upgrade(monkeypatch):
    monkeypatch.setenv("CASES_BACKEND", "sqlite")
    with closing(sqlite3.connect("cases.db")) as db:
        db.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY, title TEXT NOT NULL)")
        with pytest.raises(HTTPException) as exc:
            init_sqlite()
        assert exc.value.status_code == 503
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='case_resolutions'").fetchone()


@pytest.mark.parametrize("row", [None, {"modes": "NO_ENGINE_SUBSTITUTION"}])
def test_mysql_session_rejects_non_strict_mode_and_rolls_back(row):
    driver = SimpleNamespace(connect=MagicMock(), MySQLError=OSError, cursors=SimpleNamespace(DictCursor=dict))
    db = driver.connect.return_value
    cursor = db.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = row
    with patch.dict(sys.modules, pymysql=driver):
        res = TestClient(app).get("/cases")
    assert res.status_code == 503
    db.rollback.assert_called_once()
    db.close.assert_called_once()
    db.commit.assert_not_called()


def test_mysql_lock_then_upsert_and_readonly_lookup_without_network():
    driver = SimpleNamespace(connect=MagicMock(), MySQLError=OSError, cursors=SimpleNamespace(DictCursor=dict))
    db = driver.connect.return_value
    cursor = db.cursor.return_value.__enter__.return_value
    modes = {"modes": "STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION"}
    cursor.fetchone.side_effect = [modes, {"id": 42}, {"error": json.dumps({"detail": [ITEM]})}, modes]
    cursor.fetchall.return_value = []
    with patch.dict(sys.modules, pymysql=driver):
        client = TestClient(app)
        saved = save(client, 42)
        assert matches(client, ITEM) == []
    calls = cursor.execute.call_args_list
    sql = [" ".join(c.args[0].split()) for c in calls]
    lock = sql.index("SELECT id FROM cases WHERE id = %s FOR UPDATE")
    assert sql[lock - 1] == "START TRANSACTION"
    assert "AS new ON DUPLICATE KEY UPDATE" in sql[lock + 2]
    key = match_key([ITEM])
    assert calls[lock + 2].args[1] == (42, saved["note"], saved["verified_at"], key, store.match_hash(key))
    assert sql[-2] == "START TRANSACTION READ ONLY"
    assert calls[-1].args == (store.MYSQL_MATCHES, (store.match_hash(key), key))
    assert driver.connect.call_count == db.commit.call_count == db.close.call_count == 2
    for request in driver.connect.call_args_list:
        assert [request.kwargs[k + "_timeout"] for k in ("connect", "read", "write")] == [2, 3, 3]


def make_source(path, *, legacy=False):
    with closing(sqlite3.connect(path)) as db, db:
        # No primary keys or FKs here, so corruption checks don't rely on SQLite constraints.
        db.execute("CREATE TABLE cases(id INTEGER, title TEXT, error TEXT)")
        db.executemany("INSERT INTO cases VALUES (?, ?, ?)", [
            (n, "中文🌱", "旧文本 CANARY '" if n == 1 else '{"detail":[]}') for n in range(1, 8)])
        if not legacy:
            db.execute("CREATE TABLE case_resolutions(case_id INTEGER, note TEXT, verified_at TEXT, match_key TEXT)")
            rows = [(1, "已确认🌱", STAMP, None), (2, "未确认", None, None), (3, "旧键", STAMP, "原始🌱")]
            rows += [(n, str(n), STAMP, match_key([ITEM])) for n in range(4, 8)]
            db.executemany("INSERT INTO case_resolutions VALUES (?, ?, ?, ?)", rows)
    return path


@pytest.mark.parametrize("suffix", ["-wal", "-journal", "-shm"])
def test_refuse_sidecars_before_open(tmp_path, suffix):
    path = make_source(tmp_path / "legacy.db")
    checksum = migration.fingerprint(path)
    Path(str(path) + suffix).touch()
    with patch("sqlite3.connect") as connect, pytest.raises(migration.MigrationError, match="关闭"):
        migration.migrate(path, apply=True)
    connect.assert_not_called()
    assert hashlib.sha256(path.read_bytes()).digest() == checksum


@pytest.mark.parametrize("sql", [
    "UPDATE cases SET id=9223372036854775807 WHERE id=7",
    "UPDATE cases SET id=0 WHERE id=7",
    "INSERT INTO cases SELECT * FROM cases WHERE id=1",
    "INSERT INTO case_resolutions SELECT * FROM case_resolutions WHERE case_id=3",
    "DELETE FROM cases WHERE id=4",
])
def test_source_preflight_stops_before_target(tmp_path, sql):
    path = make_source(tmp_path / "source.db")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(sql)
    checksum = migration.fingerprint(path)
    with patch.object(migration, "mysql_cursor") as connect, pytest.raises(migration.MigrationError):
        migration.migrate(path)
    connect.assert_not_called()
    assert migration.fingerprint(path) == checksum


@pytest.mark.parametrize("stamp", [
    STAMP.replace("+00:00", "Z"), STAMP.replace("+00:00", "-01:00"),
    STAMP.replace("+", ".000000+"), STAMP.replace("02-28", "02-30"),
    STAMP.replace("+", ".1+"), STAMP + "\n",
])
def test_invalid_timestamp_blocks_both_paths(tmp_path, stamp):
    path = make_source(tmp_path / "source.db")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE case_resolutions SET verified_at=?", (stamp,))
    with pytest.raises(migration.MigrationError, match="verified_at"):
        migration.migrate(path)
    cursor = MagicMock()
    with pytest.raises(HTTPException) as err:
        store.CaseStore(cursor, True).save_resolution(1, "note", stamp, None)
    assert err.value.status_code == 503
    cursor.execute.assert_not_called()


def test_changed_source_hash_stops_migration(tmp_path):
    path = make_source(tmp_path / "old.db", legacy=True)
    with pytest.raises(migration.MigrationError, match="变化"):
        with migration.source_snapshot(path) as (snapshot, check):
            assert snapshot.max_id == 7 and not snapshot.resolutions
            with path.open("ab") as stream:
                stream.write(b"changed")
            check()


@pytest.mark.parametrize("legacy", [True, False])
def test_dry_run_read_only_without_network(tmp_path, legacy, capsys):
    path = make_source(tmp_path / "旧 样本#.db", legacy=legacy)
    checksum = migration.fingerprint(path)
    cursor = MagicMock()
    cursor.fetchone.side_effect = [None, None, {"packet_limit": 4096}]
    cursor.mogrify.return_value = "SELECT '🌱'"

    @contextmanager
    def target(*, readonly, read_timeout, write_timeout):
        assert readonly and (read_timeout, write_timeout) == (30, 30)
        yield cursor

    with patch.object(migration, "mysql_cursor", target), patch.object(migration, "check_mysql_schema"):
        assert migration.main(["--source", str(path), "--dry-run"]) == 0
    assert all(c.args[0].startswith("SELECT") for c in cursor.execute.call_args_list)
    assert cursor.mogrify.call_count == (7 if legacy else 14)
    assert checksum == migration.fingerprint(path)
    output = capsys.readouterr().out
    assert migration.WARNING in output and "CANARY" not in output and str(path) not in output
    assert ("笔记 0" if legacy else "笔记 7") in output


def test_migration_timeouts_lock_and_changed_source_after_commit(tmp_path):
    path = make_source(tmp_path / "source.db")
    driver = SimpleNamespace(connect=MagicMock(), MySQLError=OSError, cursors=SimpleNamespace(DictCursor=dict))
    db = driver.connect.return_value
    cursor = db.cursor.return_value.__enter__.return_value
    modes = {"modes": "STRICT_TRANS_TABLES"}
    cursor.fetchone.side_effect = [modes, {"acquired": 1}, modes, {"next_id": 8}]

    def commit():
        if db.commit.call_count == 1:
            with path.open("ab") as stream:
                stream.write(b"changed")

    db.commit.side_effect = commit
    with (patch.dict(sys.modules, pymysql=driver), patch.object(migration, "preflight"),
          patch.object(migration, "verify"), pytest.raises(
              migration.MigrationError, match="已提交但复核失败，请停写检查目标，勿重复导入")):
        migration.migrate(path, apply=True)
    assert driver.connect.call_count == 2
    for request in driver.connect.call_args_list:
        assert [request.kwargs[k + "_timeout"] for k in ("connect", "read", "write")] == [2, 30, 30]
    cursor.execute.assert_any_call(
        "SELECT GET_LOCK(CONCAT('cases_migrate:', LEFT(SHA2(DATABASE(), 256), 16)), 0) AS acquired")


def test_packet_bound_includes_escaped_utf8_and_command_byte():
    cursor = MagicMock()
    cursor.fetchone.side_effect = [None, None, {"packet_limit": 6}]
    cursor.mogrify.return_value = "🌱''"
    with patch.object(migration, "check_mysql_schema"), pytest.raises(migration.MigrationError, match="packet"):
        migration.preflight(cursor, migration.Snapshot([(1, "🌱", "'")], [], {}))


def test_mysql_only_readonly_foreign_key_collision_and_bad_auth(mysql, caplog):
    client = TestClient(app)
    n = create(client, ORDER)
    save(client, n)
    with store.mysql_cursor(readonly=False) as cur:
        cur.execute("UPDATE case_resolutions SET match_key=%s WHERE case_id=%s",
                    (match_key([{**ORDER, "loc": ["path", "order_id"]}]), n))
    assert not matches(client, ORDER)
    for readonly, sql in [(True, "UPDATE cases SET title='bad'"),
                          (False, "INSERT INTO case_resolutions (case_id,note) VALUES (999,'bad')"),
                          (False, "DELETE FROM cases")]:
        with pytest.raises(HTTPException) as exc:
            with store.mysql_cursor(readonly=readonly) as cur:
                cur.execute(sql)
        assert exc.value.status_code == 503
    assert client.get(f"/cases/{n}").json()["title"] == "病例🌱"
    with patch.dict(os.environ, CASES_MYSQL_PASSWORD="CANARY_WRONG_PASSWORD"):
        response = client.get("/cases")
    assert response.status_code == 503 and "CANARY" not in response.text + caplog.text


@pytest.mark.parametrize("layout", ["empty", "legacy", "full"])
def test_mysql_real_migration(mysql, tmp_path, layout):
    path = make_source(tmp_path / "source.db", legacy=layout != "full")
    if layout == "empty":
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DELETE FROM cases")
    digest = migration.fingerprint(path)
    counts = {"empty": (0, 0, 0), "legacy": (7, 0, 0), "full": (7, 7, 2)}[layout]
    assert migration.migrate(path) == counts
    client = TestClient(app)
    assert client.get("/cases").json()["items"] == []
    assert migration.migrate(path, apply=True) == counts
    if layout == "full":
        assert [r["id"] for r in matches(client, ITEM)] == [7, 6, 5]
        with store.mysql_cursor() as cur:
            cur.execute("SELECT match_key, match_hash FROM case_resolutions WHERE case_id=3")
            assert cur.fetchone() == {"match_key": "原始🌱", "match_hash": store.match_hash("原始🌱")}
    assert create(client, ORDER) > counts[0]
    for apply in (False, True):
        with pytest.raises(migration.MigrationError, match="非空"):
            migration.migrate(path, apply=apply)
    assert migration.fingerprint(path) == digest


def test_mysql_rollback_and_migration_lock(mysql, tmp_path):
    source = make_source(tmp_path / "old.db")
    with store.mysql_cursor(readonly=False) as cur:
        cur.execute(migration.LOCK_SQL)
        assert cur.fetchone()["acquired"] == 1
        with pytest.raises(migration.MigrationError, match="已有"):
            migration.migrate(source, apply=True)
    with patch.object(migration, "verify", side_effect=migration.MigrationError("rollback")):
        with pytest.raises(migration.MigrationError, match="rollback"):
            migration.migrate(source, apply=True)
    assert migration.migrate(source) == (7, 7, 2)
