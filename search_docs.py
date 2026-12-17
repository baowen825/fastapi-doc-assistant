import argparse
import sys

import chromadb

from build_index import COLLECTION_NAME, INDEX_DIR, load_embedding_model
from error_hints import RULES, build_search_queries, search_targets


def search_docs(question, limit=3):
    question = question.strip()
    if not question:
        raise ValueError("请输入要查的问题。")
    if not INDEX_DIR.is_dir():
        raise FileNotFoundError("找不到文档索引，请先运行 build_index.py。")

    client = chromadb.PersistentClient(path=str(INDEX_DIR))
    try:
        collection = client.get_collection(COLLECTION_NAME, embedding_function=None)
    except chromadb.errors.NotFoundError as error:
        raise FileNotFoundError("找不到文档库，请先运行 build_index.py。") from error

    count = collection.count()
    if count == 0:
        return []

    model = load_embedding_model()
    query_vector = model.encode("query: " + question, normalize_embeddings=True)
    result = collection.query(
        query_embeddings=[query_vector.tolist()],
        n_results=min(limit, count),
        include=["documents", "metadatas"],
    )
    return [
        {
            "text": text,
            "title": metadata["title"],
            "source_url": metadata["source_url"],
        }
        for text, metadata in zip(result["documents"][0], result["metadatas"][0], strict=True)
    ]


def rank_for_rule(source, kind, candidates):
    """Use an exact error code as evidence, plus relevant FastAPI examples."""
    if kind not in RULES:
        return candidates
    rule = {
        "title": "Pydantic Validation Errors",
        "source_url": "https://docs.pydantic.dev/latest/errors/validation_errors/",
        "text": f"## {kind} {{ #{kind} }}\n官方说明摘要：{RULES[kind]}",
    }
    # Prioritize the matching location over examples for other parameter types.
    preferred = {
        ("body", "missing"): "create-your-data-model",
        ("query", "missing"): "required-query-parameters",
        ("path", "int_parsing"): "override-the-default-exception-handlers",
        ("query", "int_parsing"): "query-parameters",
    }.get((source, kind))
    examples = [doc for doc in candidates if preferred and
                f"{{ #{preferred} }}" in doc["text"].split("\n", 1)[0]]
    if kind == "missing":
        return examples + [rule]
    return [rule] + examples


def retrieve(question, use_error_hints=False):
    targets = search_targets(question) if use_error_hints else []
    if not targets:
        return search_docs(question)

    # Round-robin across rules, one source per group before taking a second.
    groups = []
    for (source, kind), query in zip(targets, build_search_queries(question), strict=True):
        groups.append(rank_for_rule(source, kind, search_docs(query)))
    results = []
    seen = set()
    for rank in range(3):
        for group in groups:
            if rank >= len(group):
                continue
            doc = group[rank]
            key = (doc["source_url"], doc["text"].split("\n", 1)[0])
            if key not in seen:
                results.append(doc)
                seen.add(key)
                if len(results) == 3:
                    return results
    return results


def main():
    parser = argparse.ArgumentParser(description="查询 FastAPI 官方文档片段。")
    parser.add_argument("question", help="要查的问题，或用 - 从终端管道读取")
    parser.add_argument("--error-hints", action="store_true", help="从报错 JSON 提取检索线索")
    args = parser.parse_args()
    question = sys.stdin.read().strip() if args.question == "-" else args.question
    try:
        matches = retrieve(question, args.error_hints)
    except (ValueError, FileNotFoundError) as error:
        parser.error(str(error))

    print(f"问题：{question}")
    if args.error_hints:
        for query in build_search_queries(question):
            print(f"检索词：{query}")
    if not matches:
        print("文档库为空，请先运行 build_index.py。")
    for rank, match in enumerate(matches, start=1):
        heading, _, body = match["text"].partition("\n")
        preview = " ".join(body.split())[:180]
        print(f"\n{rank}. {heading.lstrip('#').strip()}")
        print(f"来源：{match['source_url']}")
        if preview:
            print(f"正文预览：{preview}")


if __name__ == "__main__":
    main()
