from pathlib import Path

CONTROL_MAP = (
    Path(__file__).resolve().parents[3]
    / "docs"
    / "integrations"
    / "notion"
    / "nuegs-control-map.md"
)


def test_nceps_nuegs_control_map_is_explicit_and_evidence_linked():
    text = CONTROL_MAP.read_text(encoding="utf-8")
    for control in (
        "CORE-AUTH-001",
        "CORE-SCOPE-001",
        "CORE-SEC-001",
        "CORE-TEST-001",
        "CORE-EVID-001",
        "CORE-REC-001",
        "CORE-REV-001",
    ):
        assert control in text
    assert "not a claim of formal adoption" in text
    assert "Draft PR #271" in text
    assert "disposable-workspace" in text
