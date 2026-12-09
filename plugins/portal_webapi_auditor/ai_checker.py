"""Multi-backend AI CLI integration (agy, gemini, claude) for independent Power Pages Web API verification."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional


SKILL_NAME = "powerpages-migrate-webapi-selectall"
SKILL_REPO_URL = "https://github.com/microsoft/power-platform-skills.git"
SKILL_SUBPATHS = {
    "powerpages-migrate-webapi-selectall": "plugins/power-pages/skills/migrate-webapi-selectall",
    "powerpages-integrate-webapi": "plugins/power-pages/skills/integrate-webapi",
    "powerpages-audit-permissions": "plugins/power-pages/skills/audit-permissions",
    "powerpages-scan-code": "plugins/power-pages/skills/scan-code",
}

BACKEND_DEFS = [
    {
        "id": "antigravity",
        "label": "Antigravity CLI (agy)",
        "program": "agy",
        "supports_effort": True,
        "skill_dir": Path.home() / ".gemini" / "config" / "skills",
    },
    {
        "id": "gemini-cli",
        "label": "Gemini CLI (gemini)",
        "program": "gemini",
        "supports_effort": False,
        "skill_dir": Path.home() / ".gemini" / "skills",
    },
    {
        "id": "claude-code",
        "label": "Claude Code (claude)",
        "program": "claude",
        "supports_effort": True,
        "skill_dir": Path.home() / ".claude" / "skills",
    },
]


def find_cli_executable(program_name: str, custom_path: Optional[str] = None) -> Optional[str]:
    """Locate a CLI executable from custom path, PATH, or standard install locations."""
    if custom_path and custom_path.strip():
        candidate = Path(custom_path.strip()).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        return None

    in_path = shutil.which(program_name)
    if in_path:
        return in_path

    home = Path.home()
    candidates = [
        home / ".gemini" / "bin" / program_name,
        home / ".local" / "bin" / program_name,
        Path("/opt/homebrew/bin") / program_name,
        Path("/usr/local/bin") / program_name,
    ]
    if program_name == "agy":
        candidates.append(Path("/Applications/Antigravity.app/Contents/Resources/app/bin/agy"))

    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def detect_ai_backends(custom_paths: Optional[dict[str, str]] = None) -> list[dict[str, Any]]:
    """Return availability metadata for all supported AI CLI backends."""
    custom_paths = custom_paths or {}
    results: list[dict[str, Any]] = []
    for b in BACKEND_DEFS:
        exe = find_cli_executable(b["program"], custom_paths.get(b["id"]))
        results.append(
            {
                "id": b["id"],
                "label": b["label"],
                "program": b["program"],
                "program_path": exe,
                "available": exe is not None,
                "supports_effort": b["supports_effort"],
                "skill_dir": str(b["skill_dir"]),
            }
        )
    return results


def list_models(backend_id: str, custom_path: Optional[str] = None) -> list[tuple[str, str]]:
    """Fetch available models for the selected backend as (id, display_name) pairs."""
    if backend_id not in ("antigravity", "agy"):
        return []

    exe = find_cli_executable("agy", custom_path)
    if not exe:
        return []
    try:
        proc = subprocess.run(
            [exe, "models"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except Exception:
        return []

    if proc.returncode != 0:
        return []

    models: list[tuple[str, str]] = []
    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if "\t" not in line:
            continue
        model_id, display_name = line.split("\t", 1)
        model_id = model_id.strip()
        display_name = display_name.strip()
        if model_id and display_name:
            models.append((model_id, display_name))
    return models


def check_skill_status(backend_id: str) -> dict[str, Any]:
    """Check whether the Power Pages Web API skill is installed for the given backend."""
    b_def = next((b for b in BACKEND_DEFS if b["id"] == backend_id), BACKEND_DEFS[0])
    skill_root = b_def["skill_dir"]
    target_skill_md = skill_root / SKILL_NAME / "SKILL.md"
    installed_list = [
        name for name in SKILL_SUBPATHS if (skill_root / name / "SKILL.md").is_file()
    ]
    return {
        "installed": target_skill_md.is_file(),
        "skill_root": str(skill_root),
        "primary_skill_path": str(target_skill_md),
        "installed_skills": installed_list,
        "missing_skills": [name for name in SKILL_SUBPATHS if name not in installed_list],
    }


def install_powerpages_skills(backend_id: str) -> tuple[bool, str]:
    """Install Microsoft Power Pages skills from microsoft/power-platform-skills into the backend's skill dir."""
    b_def = next((b for b in BACKEND_DEFS if b["id"] == backend_id), BACKEND_DEFS[0])
    skill_root: Path = b_def["skill_dir"]
    skill_root.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="pps_install_") as tmp_dir:
        try:
            proc = subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--filter=blob:none",
                    "--sparse",
                    SKILL_REPO_URL,
                    tmp_dir,
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if proc.returncode != 0:
                return False, f"Git clone failed: {proc.stderr.strip() or proc.stdout.strip()}"

            subpaths = list(SKILL_SUBPATHS.values())
            sp_proc = subprocess.run(
                ["git", "sparse-checkout", "set", *subpaths],
                cwd=tmp_dir,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if sp_proc.returncode != 0:
                return False, f"Git sparse-checkout failed: {sp_proc.stderr.strip()}"

            copied: list[str] = []
            for skill_name, rel_path in SKILL_SUBPATHS.items():
                src = Path(tmp_dir) / rel_path
                dst = skill_root / skill_name
                if src.is_dir():
                    if dst.exists():
                        shutil.rmtree(dst)
                    shutil.copytree(src, dst)
                    copied.append(skill_name)

            if not copied:
                return False, "No skill directories were found in the repository."
            return True, f"Installed {len(copied)} skill(s) into {skill_root}: {', '.join(copied)}"
        except subprocess.TimeoutExpired:
            return False, "Timed out cloning microsoft/power-platform-skills."
        except Exception as exc:
            return False, f"Failed installing skills: {exc}"


def build_independent_ai_payload(
    reconciliation: list[dict[str, Any]],
    code_occurrences: list[dict[str, Any]],
    selected_tables: Optional[list[str]] = None,
    lookup_schema_map: Optional[dict[str, dict[str, tuple[str, str]]]] = None,
    max_snippets_per_table: int = 30,
    max_snippet_chars: int = 3000,
) -> dict[str, Any]:
    """Build an independent raw-source payload WITHOUT plugin discovered/recommended fields.

    This ensures the AI analyzes the raw portal code and site settings independently
    rather than copying the plugin's regex results. Includes Dataverse lookup SchemaName
    metadata so the AI knows exact-case lookup navigation names (e.g. `crimson_Document`).
    """
    table_filter = {t.lower() for t in selected_tables} if selected_tables else None
    lookup_schema_map = lookup_schema_map or {}

    tables_payload: list[dict[str, Any]] = []
    for row in reconciliation:
        table_name = (row.get("table_name") or "").lower()
        if not table_name:
            continue
        if table_filter is not None and table_name not in table_filter:
            continue

        table_occs = [
            occ for occ in code_occurrences
            if (occ.get("table_name") or "").lower() == table_name
        ]
        # Prioritize Form XML / Portal Lookup Control / Framework metadata first so they are never truncated
        table_occs.sort(
            key=lambda o: 0 if (
                o.get("is_form_xml")
                or "Form XML" in (o.get("component_type") or "")
                or "Lookup Control" in (o.get("component_type") or "")
                or "Entity List" in (o.get("component_type") or "")
            ) else 1
        )

        raw_sources: list[dict[str, Any]] = []
        for occ in table_occs[:max_snippets_per_table]:
            comp_type = occ.get("component_type", "")
            is_form_meta = bool(
                occ.get("is_form_xml")
                or "Form XML" in comp_type
                or "Lookup Control" in comp_type
                or "Entity List" in comp_type
            )
            snippet = occ.get("context_snippet") or ""
            if len(snippet) > max_snippet_chars:
                snippet = snippet[:max_snippet_chars] + "\n... [truncated]"
            raw_sources.append(
                {
                    "source_kind": "form_metadata" if is_form_meta else "code",
                    "component_type": comp_type,
                    "component_name": occ.get("component_name", ""),
                    "line_number": occ.get("line_number", 1),
                    "raw_endpoint": occ.get("raw_endpoint", ""),
                    "context_snippet": snippet,
                }
            )

        # Deduplicate lookup metadata for this table: (schema_name, logical_name)
        seen_lookups: set[tuple[str, str]] = set()
        lookup_attrs: list[dict[str, str]] = []
        for s_name, l_name in (lookup_schema_map.get(table_name) or {}).values():
            if (s_name, l_name) not in seen_lookups:
                seen_lookups.add((s_name, l_name))
                lookup_attrs.append(
                    {
                        "logical_name": l_name,
                        "schema_name": s_name,
                        "odata_read_property": f"_{l_name}_value",
                    }
                )

        tables_payload.append(
            {
                "table_name": table_name,
                "site_setting_enabled": bool(row.get("enabled", True)),
                "current_configured_fields": row.get("configured_fields_raw", ""),
                "has_wildcard": bool(row.get("has_wildcard")),
                "lookup_attributes": sorted(lookup_attrs, key=lambda x: x["logical_name"]),
                "portal_sources": raw_sources,
            }
        )

    return {
        "purpose": "Independent Power Pages Web API field usage verification",
        "table_count": len(tables_payload),
        "tables": tables_payload,
    }


def build_independent_prompt(payload_path: str, table_names: list[str]) -> str:
    """Create the prompt instructing the AI to independently analyze raw portal sources using the skill."""
    tables_str = ", ".join(table_names) if table_names else "all tables"
    return (
        f"Use the `{SKILL_NAME}` skill (Power Pages Web API wildcard migration & least-privilege column analysis) "
        "to perform an INDEPENDENT audit of the raw portal code snippets in the JSON file below.\n\n"
        f"Read the JSON file at:\n`{payload_path}`\n\n"
        f"Tables in scope: {tables_str}\n\n"
        "Rules to apply:\n"
        "1. Inspect every `portal_sources` item (both `source_kind: \"code\"` and `source_kind: \"form_metadata\"` "
        "such as Basic Form / Multistep Form XML, Portal Lookup Controls, and Entity Lists).\n"
        "2. **Portal Form Load & Lookup Control Rule (CRITICAL):** When `source_kind` is `\"form_metadata\"` "
        "(e.g., `Basic Form (Form XML)`, `Multistep Form Step (Form XML)`, `Portal Lookup Control`), ALL fields listed "
        "in that form layout or lookup control (including primary ID `<table>id`, `statecode`, `statuscode`, and any "
        "lookup fields on the form) are required for the portal form and lookup controls to load without errors. "
        "Do NOT skip `form_metadata` blocks even though their headers start with `//`.\n"
        "3. Identify every Dataverse column logical name actually read, filtered, sorted, expanded, written, or rendered on forms.\n"
        "4. Apply Dataverse lookup dual-representation & exact-case SchemaName rules: "
        "Check `lookup_attributes` in the JSON payload. For any lookup used in reads, filters, forms, or `@odata.bind` writes, "
        "include BOTH `_<logical_name>_value` (for OData reads) AND the exact-case `schema_name` (e.g. `crimson_Document`, `OwnerId` — "
        "NEVER lowercase a lookup `schema_name`, as Power Pages Web API form/bind operations fail if lookup SchemaName casing is wrong).\n"
        "5. Flag unprojected calls (missing `$select` or `$select=*`) and provide a `$select=...` rewrite.\n"
        "6. For `source_kind: \"code\"`, ignore commented-out JS code and unrelated local JS variables.\n\n"
        "IMPORTANT: End your response with a single fenced ```json block matching this exact schema so our UI can parse and compare it:\n"
        "```json\n"
        "{\n"
        '  "tables": {\n'
        '    "<table_logical_name>": {\n'
        '      "fields_used": ["col1", "col2"],\n'
        '      "unprojected_calls": [\n'
        '        {"component": "Component Name", "reason": "No $select", "suggested_select": "col1,col2"}\n'
        "      ],\n"
        '      "component_findings": [\n'
        '        {"component": "Component Name", "component_type": "Web Template", "fields": ["col1"], "notes": "Used in $select and response handler"}\n'
        '      ],\n'
        '      "notes": "Brief summary of findings for this table"\n'
        "    }\n"
        "  }\n"
        "}\n"
        "```\n"
    )


def _parse_stream_line(line: str, backend_id: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Parse one NDJSON line from agy / gemini / claude `--output-format stream-json`.

    Returns (delta_text, final_response_text, error_message).
    """
    try:
        val = json.loads(line)
    except Exception:
        return None, None, None

    if not isinstance(val, dict):
        return None, None, None

    # Antigravity (`agy`) stream-json format
    event = val.get("event")
    if event:
        if event == "step_update":
            su = val.get("step_update") or {}
            if su.get("step_type") == "agent_response":
                delta = su.get("text_delta")
                if isinstance(delta, str) and delta:
                    return delta, None, None
        elif event == "result":
            res = val.get("result") or {}
            reply = res.get("response") if isinstance(res.get("response"), str) else None
            if res.get("status") == "ERROR":
                err = res.get("error") or "Antigravity CLI run failed."
                return None, reply, f"Antigravity: {err}"
            return None, reply, None
        elif event == "error":
            err_obj = val.get("error")
            msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj or "unknown error")
            return None, None, f"Antigravity: {msg}"
        return None, None, None

    # Gemini CLI / Claude Code stream-json format
    msg_type = val.get("type")
    if msg_type in ("assistant", "message", "result"):
        text = val.get("result") or val.get("text") or val.get("content")
        if isinstance(text, str) and text:
            return None, text, None
        msg = val.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("content"), list):
            parts = [
                blk.get("text", "")
                for blk in msg["content"]
                if isinstance(blk, dict) and isinstance(blk.get("text"), str)
            ]
            joined = "".join(parts)
            if joined:
                return None, joined, None
    elif msg_type == "content_block_delta":
        delta_obj = val.get("delta") or {}
        if isinstance(delta_obj.get("text"), str) and delta_obj["text"]:
            return delta_obj["text"], None, None
    elif msg_type == "error":
        err_obj = val.get("error")
        msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj or "unknown error")
        return None, None, f"{backend_id}: {msg}"

    return None, None, None


def extract_structured_json(text: str) -> Optional[dict[str, Any]]:
    """Extract the structured JSON block from the AI's Markdown response."""
    if not text:
        return None
    matches = re.findall(r"```json\s*(\{.*?\})\s*```", text, flags=re.S)
    for raw in reversed(matches):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and isinstance(parsed.get("tables"), dict):
                return parsed
        except Exception:
            continue
    # Fallback: try finding raw JSON object with "tables"
    m = re.search(r'(\{\s*"tables"\s*:\s*\{.*\}\s*\})', text, flags=re.S)
    if m:
        try:
            parsed = json.loads(m.group(1))
            if isinstance(parsed, dict) and isinstance(parsed.get("tables"), dict):
                return parsed
        except Exception:
            pass
    return None


def _normalize_fields_preserving_case(
    fields: list[str],
    tbl_lookup_map: dict[str, tuple[str, str]],
) -> dict[str, str]:
    """Map lowercased field key -> canonical field name (preserving exact lookup SchemaName)."""
    result: dict[str, str] = {}
    for raw in fields:
        f = str(raw).strip()
        if not f:
            continue
        low = f.lower()
        if low in tbl_lookup_map:
            s_name, l_name = tbl_lookup_map[low]
            if low.startswith("_") and low.endswith("_value"):
                result[low] = f"_{l_name}_value"
                # Ensure paired exact-case SchemaName is also present
                result.setdefault(s_name.lower(), s_name)
            else:
                result[s_name.lower()] = s_name
                # Ensure paired OData read property is also present
                read_prop = f"_{l_name}_value"
                result.setdefault(read_prop, read_prop)
        else:
            # Prefer mixed-case if already present
            if low not in result or (f != low and result[low] == low):
                result[low] = f
    return result


def compare_plugin_and_ai_results(
    reconciliation: list[dict[str, Any]],
    ai_structured: dict[str, Any],
    lookup_schema_map: Optional[dict[str, dict[str, tuple[str, str]]]] = None,
) -> dict[str, dict[str, Any]]:
    """Compare plugin reconciliation results against independent AI findings per table."""
    ai_tables = ai_structured.get("tables") or {}
    lookup_schema_map = lookup_schema_map or {}
    comparison: dict[str, dict[str, Any]] = {}

    for row in reconciliation:
        tbl = (row.get("table_name") or "").lower()
        if not tbl:
            continue
        ai_entry = ai_tables.get(tbl)
        if ai_entry is None:
            for k, v in ai_tables.items():
                if k.lower() == tbl:
                    ai_entry = v
                    break
        if not isinstance(ai_entry, dict):
            continue

        tbl_lookup_map = lookup_schema_map.get(tbl) or {}

        logic_fields_raw = row.get("recommended_fields") or ""
        logic_list = [f.strip() for f in logic_fields_raw.split(",") if f.strip()]
        if not logic_list:
            logic_list = [f.strip() for f in (row.get("discovered_fields") or []) if f.strip()]

        plugin_map = _normalize_fields_preserving_case(logic_list, tbl_lookup_map)
        ai_raw_list = [str(f).strip() for f in (ai_entry.get("fields_used") or []) if str(f).strip()]
        ai_map = _normalize_fields_preserving_case(ai_raw_list, tbl_lookup_map)

        plugin_keys = set(plugin_map.keys())
        ai_keys = set(ai_map.keys())

        agreed = [plugin_map[k] for k in sorted(plugin_keys & ai_keys)]
        ai_only = [ai_map[k] for k in sorted(ai_keys - plugin_keys)]
        logic_only = [plugin_map[k] for k in sorted(plugin_keys - ai_keys)]

        merged_map = {**ai_map, **plugin_map}
        merged = [merged_map[k] for k in sorted(merged_map.keys())]
        ai_fields_exact = [ai_map[k] for k in sorted(ai_keys)]
        plugin_fields_exact = [plugin_map[k] for k in sorted(plugin_keys)]

        comparison[tbl] = {
            "table_name": tbl,
            "plugin_fields": plugin_fields_exact,
            "ai_fields": ai_fields_exact,
            "ai_fields_csv": ",".join(ai_fields_exact),
            "merged_fields": merged,
            "merged_fields_csv": ",".join(merged),
            "agreed_fields": agreed,
            "ai_only_fields": ai_only,
            "logic_only_fields": logic_only,
            "unprojected_calls": ai_entry.get("unprojected_calls") or [],
            "component_findings": ai_entry.get("component_findings") or [],
            "notes": ai_entry.get("notes") or "",
        }

    return comparison


def run_ai_verification(
    backend_id: str,
    reconciliation: list[dict[str, Any]],
    code_occurrences: list[dict[str, Any]],
    selected_tables: Optional[list[str]] = None,
    lookup_schema_map: Optional[dict[str, dict[str, tuple[str, str]]]] = None,
    model: str = "",
    effort: str = "medium",
    custom_path: Optional[str] = None,
    on_progress: Optional[Callable[[str], None]] = None,
    timeout_seconds: int = 300,
) -> dict[str, Any]:
    """Run independent AI verification using the chosen CLI backend and return structured comparison."""
    b_def = next((b for b in BACKEND_DEFS if b["id"] == backend_id), None)
    if not b_def:
        return {"ok": False, "error": f"Unsupported AI backend: {backend_id}", "report": ""}

    exe = find_cli_executable(b_def["program"], custom_path)
    if not exe:
        return {
            "ok": False,
            "error": f"{b_def['label']} not found. Install `{b_def['program']}` or set its path.",
            "report": "",
        }

    payload = build_independent_ai_payload(
        reconciliation=reconciliation,
        code_occurrences=code_occurrences,
        selected_tables=selected_tables,
        lookup_schema_map=lookup_schema_map,
    )
    if not payload["tables"]:
        return {
            "ok": False,
            "error": "No matching tables found to verify.",
            "report": "",
        }

    table_names = [t["table_name"] for t in payload["tables"]]
    tmp_file = tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".json",
        prefix="pwa_ai_verify_",
        delete=False,
        encoding="utf-8",
    )
    try:
        json.dump(payload, tmp_file, indent=2)
        tmp_file.close()

        prompt = build_independent_prompt(tmp_file.name, table_names)
        cmd = [exe]
        if backend_id in ("antigravity", "agy"):
            cmd.append("--dangerously-skip-permissions")
            if model.strip():
                cmd.extend(["--model", model.strip()])
            if effort.strip():
                cmd.extend(["--effort", effort.strip()])
            cmd.extend(["--output-format", "stream-json", "-p", prompt])
        elif backend_id == "gemini-cli":
            if model.strip():
                cmd.extend(["-m", model.strip()])
            cmd.extend(["--output-format", "stream-json", "-p", prompt])
        elif backend_id == "claude-code":
            if model.strip():
                cmd.extend(["--model", model.strip()])
            if effort.strip():
                cmd.extend(["--effort", effort.strip()])
            cmd.extend(["--output-format", "stream-json", "--verbose", "-p", prompt])

        if on_progress:
            on_progress(f"Launching {b_def['label']} ({model or 'default'}) for {len(table_names)} table(s)...")

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

        collected_chunks: list[str] = []
        final_reply: Optional[str] = None
        last_error: Optional[str] = None

        assert proc.stdout is not None
        for line in proc.stdout:
            delta, reply, err = _parse_stream_line(line.strip(), backend_id)
            if delta:
                collected_chunks.append(delta)
                if on_progress:
                    total_len = sum(len(c) for c in collected_chunks)
                    on_progress(f"Receiving {b_def['label']} analysis... ({total_len} chars)")
            if reply:
                final_reply = reply
            if err:
                last_error = err

        stderr_output = proc.stderr.read() if proc.stderr else ""
        returncode = proc.wait(timeout=timeout_seconds)

        report_text = "".join(collected_chunks).strip() or (final_reply or "").strip()
        if returncode != 0 and not report_text:
            err_msg = last_error or stderr_output.strip() or f"{b_def['program']} exited with code {returncode}"
            return {"ok": False, "error": err_msg, "report": ""}

        if last_error and not report_text:
            return {"ok": False, "error": last_error, "report": ""}

        structured = extract_structured_json(report_text)
        comparison = (
            compare_plugin_and_ai_results(reconciliation, structured, lookup_schema_map=lookup_schema_map)
            if structured
            else {}
        )

        return {
            "ok": True,
            "error": "",
            "report": report_text,
            "structured": structured,
            "comparison": comparison,
            "tables_checked": table_names,
            "backend": b_def["label"],
            "model": model or "default",
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": f"{b_def['label']} timed out after {timeout_seconds}s.",
            "report": "",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "report": ""}
    finally:
        try:
            os.unlink(tmp_file.name)
        except OSError:
            pass
