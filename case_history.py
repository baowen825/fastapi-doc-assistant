"""Local case history. Notes never enter a document search or model prompt."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import sqlite3
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from error_hints import parse_validation_errors

router = APIRouter(prefix="/cases", tags=["排障记录"])
CaseId = Annotated[int, Field(ge=1, le=2**63 - 1)]


class CaseInput(BaseModel):
    title: str
    error: str


class Resolution(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    note: str = Field(min_length=1, max_length=800)
    verified: StrictBool


class ErrorField(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    loc: list[str | int] = Field(min_length=1)
    type: str = Field(min_length=1)


class MatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    detail: list[ErrorField] = Field(min_length=1)


@contextmanager
def database(*, readonly=True):
    uri = "file:cases.db?mode=" + ("ro" if readonly else "rw")
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            if readonly:
                db.execute("PRAGMA query_only = ON")
            yield db
    except sqlite3.Error:
        raise HTTPException(503, "本机记录暂时不可用，请检查数据库是否已初始化。") from None


def error_fields(raw):
    # Older entries can be free text, or full errors containing request values.
    try:
        errors = parse_validation_errors(raw, require_all=True)
    except RecursionError:
        return []
    return [{"loc": e["loc"], "type": e["type"]} for e in errors]


def match_key(fields):
    # Sort whole pairs, preserving array indexes, nesting and duplicate errors.
    pairs = [json.dumps([item["loc"], item["type"]], separators=(",", ":")) for item in fields]
    return "\n".join(sorted(pairs))


@router.post("")
def receive_case(case: CaseInput):
    with database(readonly=False) as db:
        cursor = db.execute("INSERT INTO cases (title, error) VALUES (?, ?)", (case.title, case.error))
        return {"id": cursor.lastrowid, "title": case.title, "error": case.error}


@router.get("")
def list_cases(limit: int = Query(20, ge=1, le=50), before: CaseId | None = None,
               case_id: CaseId | None = None):
    with database() as db:
        rows = db.execute("""
            SELECT c.id, c.title, c.error, COALESCE(r.note, '') AS note, r.verified_at
            FROM cases AS c LEFT JOIN case_resolutions AS r ON c.id = r.case_id
            WHERE (? IS NULL OR c.id < ?) AND (? IS NULL OR c.id = ?)
            ORDER BY c.id DESC LIMIT ?
        """, (before, before, case_id, case_id, limit + 1)).fetchall()
    items = []
    for row in rows[:limit]:
        record = dict(row)
        record["detail"] = error_fields(record.pop("error"))
        items.append(record)
    return {"items": items, "next_before": items[-1]["id"] if len(rows) > limit else None}


@router.post("/matches")
def match_cases(data: MatchInput):
    key = match_key(data.model_dump()["detail"])
    with database() as db:
        rows = db.execute("""
            SELECT case_id AS id, note, verified_at FROM case_resolutions
            WHERE match_key = ? AND verified_at IS NOT NULL
            ORDER BY verified_at DESC, case_id DESC LIMIT 3
        """, (key,)).fetchall()
    return {"items": [dict(row) for row in rows]}


@router.get("/{case_id}")
def get_case(case_id: CaseId):
    with database() as db:
        row = db.execute("SELECT id, title, error FROM cases WHERE id = ?", (case_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="排障记录不存在")
    return dict(row)


@router.put("/{case_id}/resolution")
def save_resolution(case_id: CaseId, data: Resolution):
    with database(readonly=False) as db:
        row = db.execute("SELECT error FROM cases WHERE id = ?", (case_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="排障记录不存在")
        fields = error_fields(row["error"])
        verified_at = datetime.now(timezone.utc).isoformat() if data.verified else None
        key = match_key(fields) if fields and data.verified else None
        db.execute("""
            INSERT INTO case_resolutions (case_id, note, verified_at, match_key)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(case_id) DO UPDATE SET
                note = excluded.note, verified_at = excluded.verified_at, match_key = excluded.match_key
        """, (case_id, data.note, verified_at, key))
    return {"id": case_id, "note": data.note, "verified_at": verified_at}
