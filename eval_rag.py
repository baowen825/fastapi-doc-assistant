"""Offline by default. --live runs only the ten historical examples, no retries."""
import argparse
import json
import os
import re
from datetime import datetime
from pathlib import Path
from time import perf_counter

from error_hints import RULES, build_search_query, describe_errors, parse_validation_errors, search_targets
from main import build_messages, complete_answer
from search_docs import retrieve, search_docs

DOCS = Path(__file__).resolve().parent / "docs"


def original_cases():
    # The two manual questions are the exact inputs from docs/cases.md.
    cases = [
        ("body-missing-error", '{"detail":[{"type":"missing","loc":["body","error"],"msg":"Field required"}]}'),
        ("query-integer", '{"detail":[{"type":"int_parsing","loc":["query","limit"],"msg":"Input should be a valid integer, unable to parse string as an integer","input":"abc"}]}'),
    ]
    old = json.loads((DOCS / "422-evaluation-results.json").read_text(encoding="utf-8"))
    cases += [(item["id"], item["question"]) for item in old["cases"]]
    if len(cases) != 10:
        raise ValueError("Historical set must contain exactly ten questions.")
    return cases


def diagnosis_messages(question, diagnostics, matches):
    """Use the same task instructions for controlled runs with and without retrieval."""
    excerpts = []
    sources = []
    for number, match in enumerate(matches, start=1):
        excerpts.append(f"[{number}] {match['title']}\n{match['text']}")
        source = {
            "number": number,
            "title": match["title"],
            "source_url": match["source_url"],
        }
        first_line = match["text"].partition("\n")[0]
        heading = re.fullmatch(r"#+ (.+) \{ #([\w-]+) \}", first_line)
        if heading:
            source["section"] = heading.group(1)
            source["source_url"] = f"{match['source_url']}#{heading.group(2)}"
        sources.append(source)
    return build_messages(question, diagnostics, excerpts), sources


def prepare(question, mode):
    if mode == "direct":
        return diagnosis_messages(question, [], [])
    if mode == "raw":
        docs = search_docs(question)
    elif mode == "v1":
        docs = search_docs(build_search_query(question))
    elif mode == "v2":
        docs = retrieve(question, use_error_hints=True)
    else:
        raise ValueError(mode)
    return diagnosis_messages(question, describe_errors(question), docs)


def save(path, payload):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def live(path):
    if not os.getenv("DEEPSEEK_API_KEY"):
        raise RuntimeError("请先配置模型密钥。")
    modes = ["direct", "v1", "v2"]
    data = {"date": datetime.now().astimezone().isoformat(), "model": "deepseek-flash",
            "system": diagnosis_messages("", [], [])[0][0]["content"],
            "max_tokens": 500, "retries": 0, "results": []}
    for i, (name, question) in enumerate(original_cases()):
        for mode in modes[i % 3:] + modes[:i % 3]:
            start = perf_counter()
            messages, sources = prepare(question, mode)
            before_model = perf_counter()
            row = {"case": name, "mode": mode, "question": question, "sources": sources,
                   "prepare_ms": round(1000 * (before_model - start), 1)}
            try:
                row.update(complete_answer(messages))
            except Exception as exc:
                # Fail closed: save no SDK message, request headers or credentials.
                row["error"] = type(exc).__name__
                row["status"] = getattr(exc, "status_code", None)
            row["total_ms"] = round(1000 * (perf_counter() - start), 1)
            data["results"].append(row)
            save(path, data)
            print(name, mode, row.get("finish_reason"), row.get("error"), row.get("status"), flush=True)
            if "error" in row:
                raise SystemExit("停止调用，请先检查已保存的返回状态。")


def rule_anchors(question, first_only):
    # No model or Chroma. Look up only exact Pydantic error codes.
    if first_only:
        types = [e["type"] for e in parse_validation_errors(question)][:1]
    else:
        types = [kind for _, kind in search_targets(question)]
    return list(dict.fromkeys(kind for kind in types if kind in RULES))


def offline(path):
    modes = ["raw", "v1", "first_rule", "rules_only", "v2"]
    from eval_fixtures import extra_cases, required_sections
    rows = []
    for name, question in original_cases() + extra_cases():
        targets = required_sections(name)
        row = {"case": name, "question": question, "targets": targets}
        for mode in modes:
            start = perf_counter()
            if mode in ("first_rule", "rules_only"):
                anchors = rule_anchors(question, first_only=mode == "first_rule")
            else:
                _, docs = prepare(question, mode)
                anchors = [doc["source_url"].partition("#")[2] for doc in docs]
            ranks = [next((i for i, a in enumerate(anchors, 1) if a in choices), None)
                     for choices in targets]
            row[mode] = {"anchors": anchors, "ranks": ranks,
                         "all_hit": all(ranks) if targets else None,
                         "ms": round((perf_counter() - start) * 1000, 1)}
        rows.append(row)
    save(path, rows)
    for group in [rows[:10], rows[10:25], rows[25:], rows]:
        scored = [r for r in group if r["targets"]]
        print(len(group), "cases;", len(scored), "scored")
        for mode in modes:
            print(mode, sum(r[mode]["all_hit"] for r in scored),
                  "misses:", [r["case"] for r in scored if not r[mode]["all_hit"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="消耗模型额度，最多 30 次调用")
    parser.add_argument("--output", type=Path, required=True, help="新建 JSON 结果文件")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("请使用新文件名，以保留之前的评测结果。")
    search_docs("FastAPI validation")  # warm up the local encoder, no API request
    if args.live:
        live(args.output)
    else:
        offline(args.output)
