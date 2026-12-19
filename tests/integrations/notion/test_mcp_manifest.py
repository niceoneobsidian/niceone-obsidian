from pathlib import Path

from scripts.validate_notion_mcp_manifest import DEFAULT_MANIFEST, validate_manifest


def test_chatgpt_mcp_manifest_passes_offline_contract_validation():
    assert validate_manifest(DEFAULT_MANIFEST, expected_tools=79) == []


def test_manifest_validator_rejects_missing_tool_schema(tmp_path: Path):
    broken = tmp_path / "broken.json"
    broken.write_text('{"tools": []}', encoding="utf-8")
    errors = validate_manifest(broken, expected_tools=79)
    assert any("execution_boundary" in error for error in errors)
    assert any("tools array" in error for error in errors)
