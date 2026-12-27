"""Exercise the local case notebook using only throwaway databases."""
from contextlib import closing
import json
from pathlib import Path
import runpy
import sqlite3
import sys

from fastapi.testclient import TestClient
import pytest

from main import app

INIT_SCRIPT = Path(__file__).resolve().with_name("init_db.py")
ORDER = {"loc": ["path", "order_id"], "type": "int_parsing"}
ITEM = {"loc": ["body", "lines", 2, "count"], "type": "missing"}
NOTE = "把订单编号放进路径，传入整数后复测通过。"


@pytest.fixture(autouse=True)
def sqlite_cli(monkeypatch):
    monkeypatch.setenv("CASES_BACKEND", "sqlite")
    monkeypatch.setattr(sys, "argv", [str(INIT_SCRIPT)])


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runpy.run_path(str(INIT_SCRIPT), run_name="__main__")
    return TestClient(app)


def save(api, *errors):
    raw = json.dumps({"detail": errors})
    res = api.post("/cases", json={"title": "422 · path.order_id", "error": raw})
    assert res.status_code == 200
    return res.json()["id"]


def update(api, number, note=NOTE, verified=True):
    res = api.put(f"/cases/{number}/resolution", json={"note": note, "verified": verified})
    assert res.status_code == 200
    return res.json()


def matches(api, *errors):
    res = api.post("/cases/matches", json={"detail": errors})
    assert res.status_code == 200
    return res.json()["items"]


def test_existing_database_preserves_records_and_hides_old_request_values(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    raw = json.dumps({"detail": [{**ORDER, "input": "PRIVATE_REQUEST"}]})
    with closing(sqlite3.connect("cases.db")) as db, db:
        db.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY, title TEXT NOT NULL, error TEXT NOT NULL)")
        db.execute("INSERT INTO cases VALUES (3, '订单', ?)", (raw,))
    runpy.run_path(str(INIT_SCRIPT), run_name="__main__")
    api = TestClient(app)
    assert api.get("/cases/3").json() == {"id": 3, "title": "订单", "error": raw}
    history = api.get("/cases")
    assert history.status_code == 200
    assert "PRIVATE_REQUEST" not in history.text
    record = history.json()["items"][0]
    assert record["detail"] == [ORDER] and record["verified_at"] is None
    update(api, 3)
    runpy.run_path(str(INIT_SCRIPT), run_name="__main__")
    assert matches(api, ORDER)[0]["note"] == NOTE
    assert api.get("/cases/3").json()["error"] == raw


def test_only_user_confirmed_notes_can_be_recalled(api):
    number = save(api, ORDER)
    assert matches(api, ORDER) == []
    assert update(api, number, verified=False)["verified_at"] is None
    assert matches(api, ORDER) == []
    stored = update(api, number, "  " + NOTE + "  ")
    assert stored["verified_at"] and stored["note"] == NOTE
    assert matches(api, ORDER) == [
        {"id": number, "note": NOTE, "verified_at": stored["verified_at"]}
    ]
    update(api, number, "还需复查", verified=False)
    assert matches(api, ORDER) == []
    assert api.get(f"/cases?case_id={number}").json()["items"][0]["note"] == "还需复查"


def test_match_requires_the_whole_error_set_with_typed_locations(api):
    update(api, save(api, ORDER, ITEM))
    assert len(matches(api, ITEM, ORDER)) == 1
    assert matches(api, ORDER) == []
    assert matches(api, ITEM, {**ORDER, "loc": ["query", "order_id"]}) == []
    assert matches(api, ITEM, {**ORDER, "type": "missing"}) == []
    assert matches(api, ORDER, {**ITEM, "loc": ["body", "lines", "2", "count"]}) == []
    assert matches(api, ORDER, {**ITEM, "loc": ["body", "lines", 3, "count"]}) == []


def test_legacy_plain_text_has_no_automatic_match(api):
    api.post("/cases", json={"title": "旧记录", "error": "端口无法连接"})
    update(api, 1)
    assert api.get("/cases").json()["items"][0]["detail"] == []
    assert matches(api, ORDER) == []


def test_history_paginates_and_shows_only_three_recent_solutions(api):
    for i in range(4):
        update(api, save(api, ORDER), f"方案 {i}")
    first = api.get("/cases?limit=2").json()
    assert [x["id"] for x in first["items"]] == [4, 3]
    second = api.get("/cases", params={"limit": 2, "before": first["next_before"]}).json()
    assert [x["id"] for x in second["items"]] == [2, 1]
    assert second["next_before"] is None
    assert [x["id"] for x in matches(api, ORDER)] == [4, 3, 2]
    assert api.get("/cases?case_id=1").json()["items"][0]["id"] == 1


def test_empty_or_implicit_verification_and_bad_lookups_are_rejected(api):
    number = save(api, ORDER)
    for invalid in ({"note": "  ", "verified": True}, {"note": NOTE},
                    {"note": NOTE, "verified": "true"}, {"note": "x" * 801, "verified": True}):
        assert api.put(f"/cases/{number}/resolution", json=invalid).status_code == 422
    assert api.put("/cases/999/resolution", json={"note": NOTE, "verified": True}).status_code == 404
    for bad in ([], [{**ORDER, "input": "blocked"}], [{"loc": ["body", True], "type": "missing"}]):
        assert api.post("/cases/matches", json={"detail": bad}).status_code == 422
    assert matches(api, ORDER) == []


def test_a_partial_or_unknown_location_does_not_turn_into_a_weaker_match(api):
    number = save(api, ORDER, {"loc": ["header", "X-Request"], "type": "missing"})
    update(api, number)
    assert matches(api, ORDER) == []


def test_out_of_range_sqlite_ids_are_client_errors(api):
    huge = 2 ** 63
    for path in (f"/cases/{huge}", f"/cases?before={huge}", f"/cases?case_id={huge}"):
        assert api.get(path).status_code == 422
    assert api.put(f"/cases/{huge}/resolution", json={"note": NOTE, "verified": True}).status_code == 422
