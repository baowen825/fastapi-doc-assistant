import argparse
import sys

import chromadb

from build_index import COLLECTION_NAME, INDEX_DIR, load_embedding_model
from error_hints import build_search_query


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


def main():
    parser = argparse.ArgumentParser(description="查询 FastAPI 官方文档片段。")
    parser.add_argument("question", help="要查的问题，或用 - 从终端管道读取")
    parser.add_argument("--error-hints", action="store_true", help="从报错 JSON 提取检索线索")
    args = parser.parse_args()
    question = sys.stdin.read().strip() if args.question == "-" else args.question
    query = build_search_query(question) if args.error_hints else question
    try:
        matches = search_docs(query)
    except (ValueError, FileNotFoundError) as error:
        parser.error(str(error))

    print(f"问题：{question}")
    if query != question:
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
