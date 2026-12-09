import json
from pathlib import Path
from urllib.request import urlopen

data_dir = Path(__file__).parent / "data"

with (data_dir / "sources.json").open(encoding="utf-8") as file:
    sources = json.load(file)

raw_dir = data_dir / "raw"
raw_dir.mkdir(exist_ok=True)

for source in sources:
    with urlopen(source["download_url"], timeout=15) as response:
        markdown = response.read().decode("utf-8")

    output_file = raw_dir / (source["id"] + ".md")
    output_file.write_text(markdown, encoding="utf-8")
    print("已保存", output_file.name)