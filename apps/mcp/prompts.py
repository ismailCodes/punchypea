"""MCP Prompts (`prompts/list`, `prompts/get`) showcasing multi-workspace & Visual Canvas workflows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError


@dataclass(frozen=True)
class PromptSpec:
    name: str
    description: str
    arguments: tuple[dict[str, Any], ...]

    def to_mcp_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "arguments": [dict(a) for a in self.arguments],
        }


PROMPT_SPECS: tuple[PromptSpec, ...] = (
    PromptSpec(
        name="plan_video_from_brief",
        description=(
            "Plan an entire creator video in Visual Canvas: spin up a YouTube Pre-Production board, "
            "search & clip Shot Inspiration references with framing and lighting notes, populate a Beat Sheet "
            "and Shot List, and hand off to Composer."
        ),
        arguments=(
            {"name": "topic", "description": "Video topic, hook, or creative brief.", "required": True},
            {"name": "workspace_slug", "description": "Optional target workspace slug or name.", "required": False},
            {
                "name": "target_platform",
                "description": "Primary platform (e.g. youtube, tiktok, instagram).",
                "required": False,
            },
        ),
    ),
    PromptSpec(
        name="weekly_cross_workspace_roundup",
        description=(
            "Generate an executive producer roundup across every accessible workspace covering scheduled posts, "
            "custom milestones, pending approvals, unread inbox items, and channel analytics deltas."
        ),
        arguments=(
            {"name": "days", "description": "Lookahead horizon in days (default 7).", "required": False},
            {"name": "focus", "description": "Optional focus area (approvals, growth, deadlines).", "required": False},
        ),
    ),
    PromptSpec(
        name="build_shot_moodboard",
        description=(
            "Curate a Visual Moodboard & Lighting board with cinematography frame searches, "
            "framing and lens references, lighting notes, and SVG flow connectors."
        ),
        arguments=(
            {"name": "concept", "description": "Visual concept or scene theme.", "required": True},
            {
                "name": "visual_mood",
                "description": "Mood/lighting cue (e.g. noir, warm tungsten, neon).",
                "required": False,
            },
            {"name": "workspace_slug", "description": "Optional target workspace slug or name.", "required": False},
        ),
    ),
    PromptSpec(
        name="repurpose_top_post",
        description=(
            "Audit recent post analytics, identify high-performing angles, and draft platform-adapted "
            "follow-ups obeying each target account's character limits and media constraints."
        ),
        arguments=(
            {"name": "post_id", "description": "Optional specific Post UUID to repurpose.", "required": False},
            {"name": "target_platforms", "description": "Comma-separated target platforms.", "required": False},
            {"name": "workspace_slug", "description": "Optional workspace slug or name.", "required": False},
        ),
    ),
    PromptSpec(
        name="triage_approvals_and_inbox",
        description=(
            "Triage awaiting post approvals and unread social inbox messages safely by surfacing blockers "
            "and staging human-reviewable reply drafts (never auto-sending without confirmation)."
        ),
        arguments=({"name": "workspace_slug", "description": "Optional workspace slug or name.", "required": False},),
    ),
)

_PROMPTS_BY_NAME: dict[str, PromptSpec] = {p.name: p for p in PROMPT_SPECS}


def list_prompts() -> dict[str, Any]:
    return {"prompts": [p.to_mcp_dict() for p in PROMPT_SPECS]}


def get_prompt(name: Any, raw_args: dict[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(name, str) or name not in _PROMPTS_BY_NAME:
        raise JsonRpcError(INVALID_PARAMS, f"Unknown prompt: {name!r}")
    spec = _PROMPTS_BY_NAME[name]
    args = raw_args or {}
    if not isinstance(args, dict):
        raise JsonRpcError(INVALID_PARAMS, "Prompt arguments must be an object")

    for arg_def in spec.arguments:
        if arg_def.get("required") and not str(args.get(arg_def["name"]) or "").strip():
            raise JsonRpcError(INVALID_PARAMS, f"Missing required prompt argument: {arg_def['name']}")

    ws_hint = str(args.get("workspace_slug") or "").strip()
    ws_clause = (
        f"Target workspace `{ws_hint}` (pass `workspace_slug='{ws_hint}'` or resolve its UUID via `list_workspaces`)."
        if ws_hint
        else "Start by calling `list_workspaces` to confirm which workspace(s) and social accounts are available."
    )

    if name == "plan_video_from_brief":
        topic = str(args["topic"]).strip()
        platform = str(args.get("target_platform") or "youtube").strip()
        text = (
            f"You are producing a creative package in PunchyPea for topic: **{topic}** (primary platform: {platform}).\n\n"
            f"1. {ws_clause}\n"
            "2. Call `create_board` with `template_key='youtube_preproduction'` and a punchy title.\n"
            "3. Search visual references via `search_shot_inspiration` (trying both `curated` and `unsplash`/`filmgrab` filters) "
            "and use `clip_shot_to_board` to save at least 2 visual references with framing, lighting, and set notes onto the board.\n"
            "4. Use `create_board_item` and `create_board_edge` to populate Script/Beat Sheet note cards, a filming checklist, "
            "and connect key beats.\n"
            "5. If `Intelligence` is ready (`get_intelligence_status`), run `intelligence_analyze(operation='score_packaging')` "
            "on top candidate titles.\n"
            "6. Present the completed board markdown (`get_board` with `format='markdown'`) and ask whether to hand off "
            "via `promote_board_to_post` or `board_to_idea`."
        )
    elif name == "weekly_cross_workspace_roundup":
        days = str(args.get("days") or "7").strip()
        focus = str(args.get("focus") or "overall pipeline health").strip()
        text = (
            f"Produce an executive multi-workspace roundup covering the next {days} days (focus: {focus}).\n\n"
            "1. Call `list_workspaces` to inspect all accessible workspaces, permissions, and counts.\n"
            f"2. Call `get_cross_workspace_agenda(days={days})` to gather scheduled posts, draft proposals, custom milestones, and pending approvals.\n"
            "3. Where `use_inbox` or `view_analytics` permissions exist, call `list_inbox_messages(status='unread')` and `get_account_analytics` for active accounts.\n"
            "4. Organize the briefing cleanly by workspace: Highlights -> Upcoming Schedule -> Approval/Inbox Blockers -> Next Recommended Actions."
        )
    elif name == "build_shot_moodboard":
        concept = str(args["concept"]).strip()
        mood = str(args.get("visual_mood") or "cinematic contrast").strip()
        text = (
            f"Build a cinematography moodboard & lighting canvas for **{concept}** (mood: {mood}).\n\n"
            f"1. {ws_clause}\n"
            "2. Call `create_board` with `template_key='moodboard'` and title matching the concept.\n"
            f"3. Run `search_shot_inspiration` for '{concept}' with mood='{mood}'.\n"
            "4. Clip 3 diverse reference shots onto the board using `clip_shot_to_board` with framing, lighting, lens, and set notes.\n"
            "5. Add a lighting & lens summary note (`create_board_item`) and link shots to lighting notes with `create_board_edge`.\n"
            "6. Summarize the visual grammar, lighting ratios, and lens choices for the team."
        )
    elif name == "repurpose_top_post":
        post_id = str(args.get("post_id") or "").strip()
        platforms = str(args.get("target_platforms") or "all allowlisted channels").strip()
        step_one = (
            f"Inspect post `{post_id}` via `get_post` and `get_post_analytics`."
            if post_id
            else "List recent published posts (`list_posts(status='published')`) and check `get_post_analytics` to pick the strongest performer."
        )
        text = (
            f"Repurpose top content into fresh platform-native drafts for: {platforms}.\n\n"
            f"1. {ws_clause}\n"
            f"2. {step_one}\n"
            "3. Check `list_accounts` for exact `char_limit`, `escaped_chars`, `requires_video`, and `supports_first_comment` rules on target accounts.\n"
            "4. Create adapted drafts via `create_draft` (never schedule or publish automatically) referencing matching evergreen media from `search_media`."
        )
    else:  # triage_approvals_and_inbox
        text = (
            "Triage awaiting post approvals and unread inbox items without taking unapproved external actions.\n\n"
            f"1. {ws_clause}\n"
            "2. Call `list_approval_queue` to inspect items awaiting review/client sign-off or with requested changes.\n"
            "3. Call `list_inbox_messages(status='unread')` for active channels.\n"
            "4. For high-priority unread questions, stage polite, concise `create_reply_draft` responses for human confirmation "
            "(NEVER call `send_reply` without explicit user sign-off), and present a clear action summary."
        )

    return {
        "description": spec.description,
        "messages": [
            {
                "role": "user",
                "content": {"type": "text", "text": text},
            }
        ],
    }
