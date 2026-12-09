import json
from pathlib import Path


def split_markdown(markdown):
    chunks = []
    current_lines = []

    for line in markdown.splitlines():
        if line.startswith("## ") and current_lines:
            chunks.append("\n".join(current_lines).strip())
            current_lines = []
        current_lines.append(line)

    if current_lines:
        chunks.append("\n".join(current_lines).strip())

    return chunks


data_dir = Path(__file__).parent / "data"
with (data_dir / "sources.json").open(encoding="utf-8") as file:
    sources = json.load(file)

records = []
for source in sources:
    document = data_dir / "raw" / (source["id"] + ".md")
    markdown = document.read_text(encoding="utf-8")
    chunks = split_markdown(markdown)

    for chunk in chunks:
        records.append({
            "title": source["title"],
            "source_url": source["url"],
            "text": chunk,
        })

    print(f"{source['title']}: {len(chunks)}")

output_file = data_dir / "chunks.json"
output_file.write_text(
    json.dumps(records, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
print(f"已保存 {len(records)} 个片段")