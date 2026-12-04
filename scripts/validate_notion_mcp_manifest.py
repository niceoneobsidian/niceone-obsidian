"""Offline validator for the dated ChatGPT-hosted Notion MCP manifest."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

DEFAULT_MANIFEST = (
    Path(__file__).resolve().parents[1]
    / "manifests"
    / "notion"
    / "chatgpt-runtime-mcp-2026-12-04.json"
)
WORKSPACES = {"obsidian_architect_space", "niceone_obsidian_space"}
VALID_ACCESS = {
    "available",
    "available_with_limit",
    "plan_required",
    "full_version_required",
    "unlisted",
}
SENSITIVE_PATTERNS = (
    re.compile(r"link_[0-9a-f]{32}", re.IGNORECASE),
    re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE),
)


def validate_manifest(path: Path = DEFAULT_MANIFEST, expected_tools: int = 79) -> list[str]:
    errors: list[str] = []
    try:
        manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"manifest could not be read: {type(exc).__name__}"]

    if manifest.get("execution_boundary") != "chatgpt_hosted_only":
        errors.append("execution_boundary must be chatgpt_hosted_only")
    if manifest.get("host") != "ChatGPT runtime":
        errors.append("host must identify the ChatGPT runtime")
    if manifest.get("tool_schema_count") != expected_tools:
        errors.append(f"tool_schema_count must be {expected_tools}")

    tools = manifest.get("tools")
    if not isinstance(tools, list):
        return errors + ["tools must be an array"]
    if len(tools) != expected_tools:
        errors.append(f"tools array must contain {expected_tools} entries")

    names: list[str] = []
    for index, tool in enumerate(tools):
        if not isinstance(tool, dict):
            errors.append(f"tools[{index}] must be an object")
            continue
        name = tool.get("name")
        if not isinstance(name, str) or not name:
            errors.append(f"tools[{index}] is missing a name")
        else:
            names.append(name)
        if (
            not isinstance(tool.get("schema_declaration"), str)
            or not tool["schema_declaration"].strip()
        ):
            errors.append(f"tools[{index}] is missing its schema declaration")
        access = tool.get("workspace_access")
        if not isinstance(access, dict) or set(access) != WORKSPACES:
            errors.append(f"tools[{index}] must include both workspace access states")
        else:
            for workspace, state in access.items():
                if not isinstance(state, dict) or state.get("status") not in VALID_ACCESS:
                    errors.append(f"tools[{index}] has an invalid access status for {workspace}")

    if len(names) != len(set(names)):
        errors.append("tool names must be unique")

    snapshots = manifest.get("workspace_access_snapshots")
    if not isinstance(snapshots, dict) or set(snapshots) != WORKSPACES:
        errors.append("workspace_access_snapshots must contain both connected workspaces")
    else:
        for workspace, snapshot in snapshots.items():
            entries = snapshot.get("tools", {}) if isinstance(snapshot, dict) else {}
            if not isinstance(entries, dict) or len(entries) != 72:
                errors.append(f"{workspace} access snapshot must contain 72 entries")
            elif any(
                not isinstance(item, dict) or item.get("status") not in VALID_ACCESS - {"unlisted"}
                for item in entries.values()
            ):
                errors.append(f"{workspace} access snapshot contains an invalid status")
        if isinstance(tools, list):
            unlisted = 0
            for tool in tools:
                if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                    continue
                key = tool["name"].removeprefix("mcp__Notion__").removeprefix("notion_")
                for workspace in WORKSPACES:
                    expected = snapshots[workspace]["tools"].get(key, {"status": "unlisted"})
                    actual = tool.get("workspace_access", {}).get(workspace, {})
                    if actual.get("status") != expected.get("status"):
                        errors.append(
                            f"{tool['name']} access status disagrees with {workspace} snapshot"
                        )
                    if expected.get("status") == "unlisted":
                        unlisted += 1
            if unlisted != 24:
                errors.append("exactly 12 tools must be unlisted in each workspace")

    access_only = manifest.get("access_only_tools")
    if not isinstance(access_only, dict) or set(access_only) != WORKSPACES:
        errors.append("access_only_tools must contain both connected workspaces")
    else:
        schema_names = {
            name.removeprefix("mcp__Notion__").removeprefix("notion_")
            for name in names
        }
        for workspace, entries in access_only.items():
            if not isinstance(entries, dict) or len(entries) != 5:
                errors.append(f"{workspace} must preserve the five access-only tools")
                continue
            if schema_names.intersection(entries):
                errors.append(f"{workspace} access-only entries overlap the schema manifest")
            if any(
                not isinstance(item, dict) or item.get("status") not in VALID_ACCESS - {"unlisted"}
                for item in entries.values()
            ):
                errors.append(f"{workspace} access-only entries contain an invalid status")

    status_vocabulary = set(manifest.get("status_vocabulary", []))
    if not VALID_ACCESS.issubset(status_vocabulary):
        errors.append("status_vocabulary is missing a required status")

    serialized = json.dumps(manifest, ensure_ascii=False)
    if any(pattern.search(serialized) for pattern in SENSITIVE_PATTERNS):
        errors.append("manifest contains a connector account identifier or email address")
    if "chatgpt_hosted_only" not in serialized:
        errors.append("manifest is missing the host execution boundary marker")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--expected-tools", type=int, default=79)
    args = parser.parse_args()
    errors = validate_manifest(args.manifest, args.expected_tools)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"OK: validated {args.expected_tools} ChatGPT-hosted Notion tool schemas")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
