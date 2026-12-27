"""V2.1 routing: deterministic decisions, no model calls and no writes."""
import json
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from error_hints import LOCATIONS, RULES, parse_validation_errors, query_for
from evidence import Evidence
from ranking import bm25, document, reciprocal_rank_fusion

CHUNKS = Path(__file__).resolve().parent / "data" / "chunks.json"
# Preserve the old evaluation's 11-rule snapshot in error_hints.py.
RULE_TEXT = {
    **RULES,
    "literal_error": "输入不属于允许的固定取值，请按报错的 ctx.expected 或接口定义核对。",
}
RULE_URL = "https://docs.pydantic.dev/latest/errors/validation_errors/"
MAX_DOC_QUERIES = 3
CLARIFICATION = "请补充脱敏后的 FastAPI 响应 detail，保留每条错误的 loc、type 和 msg，才能确定出错字段。"


@dataclass(frozen=True)
class Plan:
    name: str
    rules: tuple[str, ...] = ()
    queries: tuple[str, ...] = ()


@dataclass
class SearchResult:
    route: str
    items: list[Evidence]
    degraded: bool = False
    chunks_state: str = "ok"

    @property
    def status(self):
        if not self.items:
            return "empty" if self.chunks_state == "ok" else "unavailable"
        return "degraded" if self.degraded else "ok"


def needs_details(text):
    # Only intercept incomplete reports, never a substantive question mentioning 422.
    short = re.sub(r"[\s。！!，,？?：:.]+", "", text.lower())
    incomplete = re.fullmatch(
        r"(?:为什么)?(?:我的|我)?(?:fastapi)?(?:接口|请求)?(?:返回了?|报错|报了?|http)?"
        r"(?:422(?:unprocessable(?:content|entity))?|fieldrequired|inputshouldbeavalidinteger)"
        r"(?:错误|报错)?(?:具体哪里错了|怎么办|怎么解决)?", short
    )
    if incomplete:
        return True
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return False
    return isinstance(payload, dict) and isinstance(payload.get("detail"), list)


def route_query(question: str, use_error_hints=True) -> Plan:
    text = question.strip()
    if not text:
        raise ValueError("请输入问题或报错内容。")
    if not use_error_hints:
        return Plan("vector", queries=(text,))

    errors = parse_validation_errors(text)
    if not errors:
        if needs_details(text):
            return Plan("clarify")
        if text.lower() in RULE_TEXT:
            return Plan("rules", (text.lower(),))
        # Preserve the entire question for semantic search even if a code is present.
        codes = tuple(sorted(set(re.findall(r"[a-z]+_[a-z_]+", text.lower())) & RULE_TEXT.keys()))
        return Plan("mixed" if codes else "hybrid", codes, (text,))

    pairs = sorted({(e["loc"][0], e["type"]) for e in errors})
    # Only expensive document searches are capped. Do not drop the fourth rule.
    rules = tuple(sorted({kind for _, kind in pairs if kind in RULE_TEXT}))
    queries = []
    for location, kind in pairs:
        if kind == "missing" and location in {"body", "query"}:
            queries.append(query_for(location, kind))
        elif kind not in RULE_TEXT:
            queries.append(f"FastAPI {LOCATIONS[location]} validation {kind}")
    name = "mixed" if rules and queries else "rules" if rules else "hybrid"
    return Plan(name, rules, tuple(queries[:MAX_DOC_QUERIES]))


def rule_evidence(kind: str) -> Evidence:
    return Evidence(id="rule:" + kind, source_type="error_rule",
                    title="Pydantic Validation Errors", content=RULE_TEXT[kind],
                    source_url=RULE_URL + "#" + kind, metadata={"section": kind})


def read_documents(*, bounded=False) -> list[Evidence]:
    """Use the same local chunks as build_index.py, no extra download."""
    if bounded:
        # The stdio adapter never follows a redirected data directory or file.
        if CHUNKS.resolve() != CHUNKS or (CHUNKS.exists() and not CHUNKS.is_file()):
            raise ValueError("Invalid chunks path")
        limit = 2 * 1024 * 1024
        with CHUNKS.open("rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("Oversized chunks")
        chunks = json.loads(raw.decode("utf-8"))
        if not isinstance(chunks, list):
            raise ValueError("Invalid chunks")
    elif not CHUNKS.is_file():
        return []
    else:
        chunks = json.loads(CHUNKS.read_text(encoding="utf-8"))
    return [document(chunk) for chunk in chunks]


def vector_documents(text: str, limit=3) -> list[Evidence]:
    from search_docs import search_docs

    matches = search_docs(text) if limit == 3 else search_docs(text, limit=limit)
    return [document(match) for match in matches]


OFFLINE_ERRORS = (FileNotFoundError, ImportError, OSError, RuntimeError, ValueError, sqlite3.Error)


def _vector_ready():
    # Inspect the existing process cache without importing or initializing Chroma/E5.
    index = sys.modules.get("build_index")
    loader = getattr(index, "load_embedding_model", None)
    return bool(loader and loader.cache_info().currsize
                and (index.INDEX_DIR / "chroma.sqlite3").is_file())


def retrieve_for_error(location: str, error_type: str, *, allow_vectors=True) -> SearchResult:
    """One typed lookup. No model warmup, untrusted search text or generated answer."""
    if location not in LOCATIONS or error_type not in RULE_TEXT:
        return SearchResult("rules", [])
    queries = ()
    if error_type == "missing" and location in ("body", "query"):
        queries = (query_for(location, error_type),)
    plan = Plan("mixed" if queries else "rules", (error_type,), queries)
    return _retrieve_plan(plan, warm_only=True, allow_vectors=allow_vectors)


def retrieve_evidence(question: str, use_error_hints=True, *, allow_vectors=True) -> SearchResult:
    return _retrieve_plan(route_query(question, use_error_hints), allow_vectors=allow_vectors)


def _retrieve_plan(plan, *, warm_only=False, allow_vectors=True):
    if plan.name == "vector" and allow_vectors:
        try:
            return SearchResult(plan.name, vector_documents(plan.queries[0]))
        except OFFLINE_ERRORS as exc:
            raise FileNotFoundError("本地向量索引不可用。") from exc
    rules = [rule_evidence(kind) for kind in plan.rules]
    if not plan.queries:
        return SearchResult(plan.name, rules)

    degraded = not allow_vectors
    chunks_state = "ok"
    try:
        docs = read_documents() if allow_vectors else read_documents(bounded=True)
    except FileNotFoundError:
        docs, degraded = [], True
        if not allow_vectors:
            chunks_state = "missing"
    except (*OFFLINE_ERRORS, KeyError, TypeError, AttributeError):
        docs, degraded = [], True
        if not allow_vectors:
            chunks_state = "error"
    groups = []
    missing_index = None
    for query in plan.queries:
        try:
            keyword = bm25(query, docs)
        except OFFLINE_ERRORS:
            keyword, degraded = [], True
        vector = []
        if allow_vectors:
            try:
                if warm_only and not _vector_ready():
                    raise FileNotFoundError("本地向量检索未就绪。")
                vector = vector_documents(query, limit=5)
                if warm_only and not vector:
                    degraded = True
            except OFFLINE_ERRORS:
                degraded = True
                missing_index = FileNotFoundError("本地向量索引不可用。")
        ranked = reciprocal_rank_fusion(keyword, vector)
        # Only include the matching parameter source for "missing" errors.
        if query == query_for("body", "missing"):
            ranked = [d for d in ranked if d.source_url.endswith("#create-your-data-model")]
        elif query == query_for("query", "missing"):
            ranked = [d for d in ranked if d.source_url.endswith("#required-query-parameters")]
        groups.append(ranked)

    # Take one result per query in turn, deduplicating identical sections.
    selected = {}
    for rank in range(3):
        for group in groups:
            if rank < len(group):
                selected.setdefault(group[rank].id, group[rank])
    examples = list(selected.values())[:max(0, 3 - len(rules))]
    if not examples and not rules and missing_index:
        raise missing_index
    # Keep the specific FastAPI example first for a single missing-field rule.
    items = examples + rules if plan.rules == ("missing",) else rules + examples
    return SearchResult(plan.name, items, degraded, chunks_state)
