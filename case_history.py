"""Local case history. Notes never enter a document search or model prompt."""
from datetime import datetime, timezone
import json
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from case_store import database as database, records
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
    with records(readonly=False) as db:
        cursor = db.execute("INSERT INTO cases (title, error) VALUES (?, ?)", (case.title, case.error))
        return {"id": cursor.lastrowid, "title": case.title, "error": case.error}


@router.get("")
def list_cases(limit: int = Query(20, ge=1, le=50), before: CaseId | None = None,
               case_id: CaseId | None = None):
    with records() as db:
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
    with records() as db:
        rows = db.matches(key)
    return {"items": [dict(row) for row in rows]}


@router.get("/{case_id}")
def get_case(case_id: CaseId):
    with records() as db:
        row = db.execute("SELECT id, title, error FROM cases WHERE id = ?", (case_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="排障记录不存在")
    return dict(row)


@router.put("/{case_id}/resolution")
def save_resolution(case_id: CaseId, data: Resolution):
    with records(readonly=False) as db:
        row = db.error_for_update(case_id)
        if row is None:
            raise HTTPException(status_code=404, detail="排障记录不存在")
        fields = error_fields(row["error"])
        verified_at = datetime.now(timezone.utc).isoformat() if data.verified else None
        key = match_key(fields) if fields and data.verified else None
        db.save_resolution(case_id, data.note, verified_at, key)
    return {"id": case_id, "note": data.note, "verified_at": verified_at}
