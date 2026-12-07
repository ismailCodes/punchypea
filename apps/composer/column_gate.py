"""Configurable Kanban column readiness gate for Ideas cards.

When enabled via Django settings / environment variables (disabled by default),
cards cannot enter the configured target column until required markdown
sections, non-placeholder section values, and inline metadata fields are filled.

Settings (all optional; empty ``IDEA_GATE_WORKSPACES`` or ``IDEA_GATE_COLUMN``
disables gating):
    IDEA_GATE_WORKSPACES: list[str] of workspace UUIDs (or ``["*"]`` for all).
    IDEA_GATE_COLUMN: target column name matched case-insensitively.
    IDEA_GATE_TEMPLATE_PATH: optional markdown template file whose lines count as
        placeholders rather than completed content.
    IDEA_GATE_REQUIRED_SECTIONS: list[str] of required section headings.
    IDEA_GATE_SECTION_ALIASES: dict[str, str] mapping alternative heading names
        to a canonical required section (e.g. ``{"steps": "Method"}``).
    IDEA_GATE_NO_BLANK_SECTIONS: list[str] of sections where unresolved bracket
        placeholders (matching ``IDEA_GATE_BLANK_PATTERN``) block transition.
    IDEA_GATE_REQUIRED_FIELDS: dict[str, str] mapping display field name to a
        regex matching the key name in ``Key: value`` lines.
    IDEA_GATE_BLANK_PATTERN: regex string for unresolved placeholders.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings


def _gated_workspaces() -> set[str]:
    raw = getattr(settings, "IDEA_GATE_WORKSPACES", ()) or ()
    if isinstance(raw, str):
        raw = [w.strip() for w in raw.split(",") if w.strip()]
    return {str(w).strip() for w in raw if str(w).strip()}


def _gated_column() -> str:
    return (getattr(settings, "IDEA_GATE_COLUMN", "") or "").strip()


def _required_sections() -> list[str]:
    raw = getattr(settings, "IDEA_GATE_REQUIRED_SECTIONS", ()) or ()
    if isinstance(raw, str):
        return [s.strip() for s in raw.split(",") if s.strip()]
    return [str(s).strip() for s in raw if str(s).strip()]


def _section_aliases() -> dict[str, str]:
    raw = getattr(settings, "IDEA_GATE_SECTION_ALIASES", None) or {}
    return {str(k).strip().lower(): str(v).strip().lower() for k, v in raw.items() if str(k).strip() and str(v).strip()}


def _no_blank_sections() -> set[str]:
    raw = getattr(settings, "IDEA_GATE_NO_BLANK_SECTIONS", ()) or ()
    if isinstance(raw, str):
        raw = [s.strip() for s in raw.split(",") if s.strip()]
    return {str(s).strip().lower() for s in raw if str(s).strip()}


def _required_fields() -> dict[str, str]:
    raw = getattr(settings, "IDEA_GATE_REQUIRED_FIELDS", None) or {}
    return {str(k): str(v) for k, v in raw.items() if str(k).strip() and str(v).strip()}


def _blank_regex() -> re.Pattern[str]:
    pattern = getattr(settings, "IDEA_GATE_BLANK_PATTERN", r"\[\s*\??[^\]]{0,12}\]")
    return re.compile(pattern)


def is_gated(workspace_id) -> bool:
    """Return True when the given workspace has column gating active."""
    workspaces = _gated_workspaces()
    if not workspaces or not _gated_column():
        return False
    return "*" in workspaces or str(workspace_id) in workspaces


def _template_text() -> str:
    path_str = (getattr(settings, "IDEA_GATE_TEMPLATE_PATH", "") or "").strip()
    if not path_str:
        return ""
    try:
        return Path(path_str).read_text(encoding="utf-8")
    except OSError:
        return ""


def _section_names(template_text: str, required: list[str], aliases: dict[str, str]) -> set[str]:
    names = re.findall(r"^## ([^\n(]*)", template_text, flags=re.M)
    return {n.strip().lower() for n in names if n.strip()} | {n.lower() for n in required} | set(aliases.keys())


def _parse_sections(text: str, names: set[str], aliases: dict[str, str]) -> dict[str, str]:
    """Extract markdown/plain headings and their bodies.

    Supports both ``## Heading`` and standalone section titles on their own line
    (e.g. ``**Notes**`` or ``Notes:``) for hand-written cards.
    """
    found: dict[str, str] = {}
    heading: str | None = None
    body: list[str] = []
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        bare = line.strip().strip("#*").strip().rstrip(":").strip().lower()
        known = len(bare) <= 40 and any(bare == n or bare.startswith(n + " ") for n in names)
        if line.startswith("## ") or (known and not line.lstrip().startswith("-")):
            canonical = aliases.get(bare, bare)
            if canonical == heading and not line.startswith("## "):
                body.append(line)
                continue
            if heading is not None:
                found.setdefault(heading, "\n".join(body))
            heading, body = canonical, []
        elif heading is not None:
            body.append(line)
    if heading is not None:
        found.setdefault(heading, "\n".join(body))
    return found


def _get_section(sections: dict[str, str], name: str) -> str | None:
    target = name.lower()
    for heading, body in sections.items():
        if heading == target or heading.startswith(target + " "):
            return body
    return None


def _nonempty_lines(body: str | None) -> list[str]:
    return [line.strip() for line in (body or "").splitlines() if line.strip()]


def _field_values(text: str | None, pattern: str) -> list[str]:
    regex = rf"(?:^|\|)[ \t]*-?[ \t]*(?:{pattern})\b[^:\n|]*:[ \t]*([^|\n]*)"
    return [v.strip() for v in re.findall(regex, text or "", flags=re.M | re.I)]


def missing(description: str | None) -> list[str]:
    """Return human-readable problems blocking readiness, or ``[]`` when ready."""
    required = _required_sections()
    aliases = _section_aliases()
    no_blanks = _no_blank_sections()
    required_fields = _required_fields()
    template_text = _template_text()
    blank_re = _blank_regex()

    names = _section_names(template_text, required, aliases)
    card_sections = _parse_sections(description or "", names, aliases)
    template_sections = _parse_sections(template_text, names, aliases)
    problems: list[str] = []

    for name in required:
        body = _get_section(card_sections, name)
        if body is None:
            problems.append(f"{name}: section missing")
            continue
        placeholder = set(_nonempty_lines(_get_section(template_sections, name)))
        if not [line for line in _nonempty_lines(body) if line not in placeholder]:
            problems.append(f"{name}: still empty")
            continue
        if name.lower() in no_blanks:
            blanks = [line for line in _nonempty_lines(body) if blank_re.search(line)]
            if blanks:
                problems.append(f"{name}: unresolved placeholders in " + "; ".join(blanks[:3]))

    for field_label, pattern in required_fields.items():
        empty_vals = set(_field_values(template_text, pattern))
        if not [v for v in _field_values(description, pattern) if v and v not in empty_vals]:
            problems.append(f"{field_label}: missing value")

    return problems


def refusal(description: str | None, workspace_id, group_name: str | None) -> str | None:
    """Return a refusal message if moving into ``group_name`` is blocked, else ``None``."""
    gated_col = _gated_column()
    if not is_gated(workspace_id) or (group_name or "").strip().lower() != gated_col.lower():
        return None
    problems = missing(description)
    if not problems:
        return None
    return f'This card cannot move to "{gated_col}" yet. Complete first:\n- ' + "\n- ".join(problems)
