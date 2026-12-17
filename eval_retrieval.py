"""Local retrieval checks. The optional API replay replaces model generation."""
import argparse
import json
import os
from pathlib import Path
from time import perf_counter

from ranking import bm25, reciprocal_rank_fusion
from retrieval import read_documents, retrieve_evidence, vector_documents

DOCS = Path(__file__).resolve().parent / "docs"


def score(anchors, targets):
    ranks = [next((i for i, value in enumerate(anchors, 1) if value in accepted), None)
             for accepted in targets]
    return {"anchors": anchors, "ranks": ranks, "covered": all(ranks) if targets else None}


def anchors(items):
    return [(item.source_url or item.id).partition("#")[2] for item in items]


def verify_api(rows):
    """Replay the Vue request contract without using any model credentials."""
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from main import app

    clarified = 0
    with TestClient(app) as client, patch("main.OpenAI", side_effect=AssertionError("Real model disabled")), \
         patch("main.complete_answer", side_effect=lambda messages: {"answer": "offline"}) as mock:
        for case, (question, route, expected) in enumerate(rows, 1):
            before = mock.call_count
            response = client.post("/ask/rag", json={"question": question, "use_error_hints": True})
            response.raise_for_status()
            body = response.json()
            sources = body["sources"]
            found = [item["source_url"].partition("#")[2] for item in sources]
            numbers = [item["number"] for item in sources]
            if body["route"] != route or found != expected or numbers != list(range(1, len(found) + 1)):
                raise AssertionError(f"Request {case}: unexpected route or sources: {found!r}")
            if route == "clarify":
                if mock.call_count != before or "detail" not in body["answer"]:
                    raise AssertionError(f"Request {case}: expected local clarification")
                clarified += 1
            else:
                if mock.call_count != before + 1 or body["answer"] != "offline":
                    raise AssertionError(f"Request {case}: expected one mocked answer")
                prompt = mock.call_args.args[0][1]["content"]
                if any(f"[{s['number']}] {s['title']}" not in prompt for s in sources):
                    raise AssertionError(f"Request {case}: source numbers missing from prompt")
    return {"requests": len(rows), "mock_answers": mock.call_count, "clarifications": clarified}


def evaluate(check_api=False):
    docs = read_documents()
    if not docs:
        raise RuntimeError("请先构建 data/chunks.json 和本地 Chroma 索引。")
    baseline = json.loads((DOCS / "422-v2-retrieval.json").read_text(encoding="utf-8"))
    queries = json.loads((DOCS / "queries-21.json").read_text(encoding="utf-8"))
    checks = json.loads((DOCS / "queries-21-check.json").read_text(encoding="utf-8"))
    ids = [row["id"] for row in queries + checks]
    if len(ids) != len(set(ids)) or any(not row["acceptable"] for row in queries + checks):
        raise ValueError("文档题编号必须唯一，每题至少要有一个可接受的章节。")
    vector_documents("FastAPI validation")  # warm up once outside timing
    cases = []
    for old in baseline:
        start = perf_counter()
        result = retrieve_evidence(old["question"])
        elapsed = round(1000 * (perf_counter() - start), 2)
        found = anchors(result.items)
        targets = old["targets"]
        cases.append({
            "case": old["case"], "route": result.route, "retrieval_ms": elapsed,
            "old_top3": score(old["v2"]["anchors"][:3], targets),
            "new_top3": score(found[:3], targets), "new_all": score(found, targets),
        })

    language = []
    for q in queries + checks:
        question = q["question"]
        row = dict(q, group="development" if q in queries else "check")
        keyword = bm25(question, docs)
        vector = vector_documents(question, limit=5)
        methods = {
            "bm25": keyword,
            "vector": vector,
            "keep_leaders": reciprocal_rank_fusion(keyword, vector, keep_leaders=True),
            "hybrid": retrieve_evidence(question).items,
        }
        for name, items in methods.items():
            row[name] = score(anchors(items)[:3], [q["acceptable"]])
        language.append(row)

    graded = [c for c in cases if c["new_all"]["covered"] is not None]
    other = [c for c in cases if c["new_all"]["covered"] is None]
    summary = {
        "docs": len(docs), "structured": len(graded), "insufficient": len(other),
        "clarify": sum(c["route"] == "clarify" for c in other),
        "language": len(language),
    }
    for m in ("old_top3", "new_top3", "new_all"):
        summary[m] = sum(c[m]["covered"] for c in graded)
    for split in ("development", "check", "combined"):
        split_rows = [r for r in language if split == "combined" or r["group"] == split]
        summary[split] = {"n": len(split_rows)}
        for m in ("bm25", "vector", "keep_leaders", "hybrid"):
            summary[split][m] = {"top1": sum(row[m]["ranks"][0] == 1 for row in split_rows),
                                 "top3": sum(row[m]["covered"] for row in split_rows)}
    if check_api:
        replay = [(old["question"], new["route"], new["new_all"]["anchors"])
                  for old, new in zip(baseline, cases, strict=True)]
        replay += [(row["question"], "hybrid", row["hybrid"]["anchors"]) for row in language]
        summary["api"] = verify_api(replay)
    return {"summary": summary, "cases": cases, "questions": language}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线复测 30 个旧案例和 20 条文档查询")
    parser.add_argument("--check-api", action="store_true", help="同时用模拟回答检查网页后端接口")
    parser.add_argument("--output", type=Path, help="新的结果文件，不覆盖已有文件")
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("结果文件已存在，请更换文件名。")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    results = evaluate(check_api=args.check_api)
    print(json.dumps(results["summary"], indent=2))
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(results, out, indent=2, ensure_ascii=False)
            out.write("\n")
