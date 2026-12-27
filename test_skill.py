"""Offline consistency checks for the packaged V3.2 troubleshooting skill."""
import json
import re
from pathlib import Path

import mcp_tools
import retrieval

ROOT = Path(__file__).resolve().parent
SKILL_DIR = ROOT / "skills" / "fastapi-422-troubleshooter"
SKILL_MD = SKILL_DIR / "SKILL.md"
DISCIPLINE_MD = SKILL_DIR / "references" / "discipline.md"
CONTRACTS_MD = SKILL_DIR / "references" / "tool-contracts.md"
EVALS_JSON = SKILL_DIR / "evals" / "evals.json"
TRIGGER_JSON = SKILL_DIR / "evals" / "trigger_evals.json"
GUIDE_MD = ROOT / "docs" / "skill.md"
ALLOWED_KEYS = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    assert match, "SKILL.md must start with LF-delimited YAML frontmatter"
    raw, body = match.groups()
    data: dict[str, str] = {}
    for line in raw.splitlines():
        assert line.strip() and ":" in line, f"Unsupported frontmatter line: {line!r}"
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        assert key not in data, f"Duplicate frontmatter key: {key}"
        data[key] = value
    return data, body


def _skill_files() -> list[Path]:
    return sorted(p for p in SKILL_DIR.rglob("*") if p.is_file())


def test_skill_frontmatter_and_length():
    content = SKILL_MD.read_text(encoding="utf-8")
    assert "\r\n" not in content, "SKILL.md should use LF line endings for portable validation"
    fm, body = _parse_frontmatter(content)
    assert set(fm).issubset(ALLOWED_KEYS)
    assert fm["name"] == SKILL_DIR.name
    assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", fm["name"])
    assert len(fm["name"]) <= 64
    assert fm.get("description")
    assert "<" not in fm["description"] and ">" not in fm["description"]
    assert len(fm["description"]) <= 1024
    assert fm.get("license") == "MIT"
    assert len(fm.get("compatibility", "")) <= 500
    assert body.strip()
    assert len(content.splitlines()) < 500


def test_skill_links_are_self_contained():
    root_resolved = SKILL_DIR.resolve()
    for path in (SKILL_MD, DISCIPLINE_MD, CONTRACTS_MD):
        text = path.read_text(encoding="utf-8")
        for target in LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (path.parent / target).resolve()
            assert resolved.is_relative_to(root_resolved), f"{path.name} escapes skill root: {target}"
            assert resolved.is_file(), f"Broken link in {path.name}: {target}"


def test_skill_matches_mcp_server_and_tool_contracts():
    server_src = (ROOT / "mcp_server.py").read_text(encoding="utf-8")
    server_match = re.search(r'Server\("([^"]+)",\s*version="([^"]+)"', server_src)
    assert server_match, "Could not locate Server(name, version=...) in mcp_server.py"
    server_name, server_version = server_match.groups()

    skill_text = SKILL_MD.read_text(encoding="utf-8")
    contracts_text = CONTRACTS_MD.read_text(encoding="utf-8")

    for text in (skill_text, contracts_text):
        assert f"`{server_name}`" in text
        assert f"`{server_version}`" in text
        for tool_name in mcp_tools.TOOLS:
            assert f"`{tool_name}`" in text, f"Missing tool name {tool_name}"

    for label in ("事实", "候选", "推断", "已验证", "强转差异"):
        assert label in skill_text, f"Missing evidence label {label}"
    assert "verified: []" in skill_text

    expected_tokens = (
        list(mcp_tools.ErrorCode.__args__)
        + list(mcp_tools.Result.model_fields["status"].annotation.__args__)
        + list(mcp_tools.Checked.model_fields["static_status"].annotation.__args__)
        + list(mcp_tools.EvidenceResult.model_fields["chunks_state"].annotation.__args__)
        + list(mcp_tools.EvidenceResult.model_fields["route"].annotation.__args__)
        + list(mcp_tools.Action.__args__)
        + list(mcp_tools.Suggestion.model_fields["state"].annotation.__args__)
        + list(mcp_tools.Candidate.model_fields["kind"].annotation.__args__)
        + list(mcp_tools.Area.__args__)
        + list(mcp_tools.Contract.model_fields["method"].annotation.__args__)
        + sorted(retrieval.RULE_TEXT)
    )
    for token in expected_tokens:
        assert f"`{token}`" in contracts_text, f"Contract drift: missing `{token}`"

    section_total = sum(len(v) for v in mcp_tools.SECTIONS.values())
    assert f"`{section_total}`" in contracts_text
    assert f"{len(retrieval.RULE_TEXT)} 条" in contracts_text
    assert mcp_tools.NOTICE in contracts_text


def test_no_machine_paths_secrets_or_curl_commands():
    docs = _skill_files() + [GUIDE_MD]
    for path in docs:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"(?i)[a-z]:\\users\\|/users/|/home/", text), f"Machine path in {path}"
        assert not re.search(r"DEEPSEEK_API_KEY\s*=\s*\S+", text), f"Key assignment in {path}"
        assert not re.search(r"\bsk-[A-Za-z0-9]{16,}", text), f"Key-like token in {path}"
    for path in (SKILL_MD, DISCIPLINE_MD, CONTRACTS_MD, GUIDE_MD):
        text = path.read_text(encoding="utf-8")
        for block in FENCE_RE.findall(text):
            assert not re.search(r"(?im)^\s*curl(?:\.exe)?\s+", block), f"Executable curl block in {path}"


def test_guide_links_exist():
    text = GUIDE_MD.read_text(encoding="utf-8")
    for target in LINK_RE.findall(text):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        assert (GUIDE_MD.parent / target).resolve().exists(), f"Broken link in docs/skill.md: {target}"


def test_evals_and_trigger_sets_are_well_formed():
    evals = json.loads(EVALS_JSON.read_text(encoding="utf-8"))
    assert evals["skill_name"] == SKILL_DIR.name
    items = evals["evals"]
    assert len(items) == 8
    assert len({item["id"] for item in items}) == len(items)
    for item in items:
        assert type(item["id"]) is int
        assert item["prompt"].strip()
        assert item["expected_output"].strip()
        assert isinstance(item["files"], list)
        assert isinstance(item["expectations"], list) and item["expectations"]
        assert all(isinstance(e, str) and e.strip() for e in item["expectations"])

    triggers = json.loads(TRIGGER_JSON.read_text(encoding="utf-8"))
    assert len(triggers) == 20
    assert len({entry["query"].strip() for entry in triggers}) == 20
    assert sum(1 for entry in triggers if entry["should_trigger"] is True) == 10
    assert sum(1 for entry in triggers if entry["should_trigger"] is False) == 10
    for entry in triggers:
        assert set(entry) == {"query", "should_trigger"}
        assert isinstance(entry["query"], str) and entry["query"].strip()
        assert type(entry["should_trigger"]) is bool
