"""``/api/v1/ideas/*`` — read and write the workspace's Ideas board.

The board is a Kanban of ``IdeaGroup`` columns holding ``Idea`` cards.
Agents can use it as the planning record for upcoming content: the card's
description holds the plan, and its column holds the stage. Writes require
``create_posts``, the same permission the composer's idea views enforce.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from django.db import transaction
from django.db.models import Count, Max
from django.http import HttpRequest
from ninja import Router, Schema, Status
from ninja.errors import HttpError

from apps.api.limits import enforce_http_rate_limits
from apps.api.middleware import log_audit_entry
from apps.api.scoping import require_rest_workspace
from apps.composer.column_gate import refusal
from apps.composer.models import Idea, IdeaGroup

router = Router(tags=["ideas"])


class IdeaGroupOut(Schema):
    id: uuid.UUID
    name: str
    position: int
    ideas: int


class IdeaOut(Schema):
    id: uuid.UUID
    title: str
    description: str
    tags: list[str]
    group_id: uuid.UUID | None
    group: str | None
    position: int
    created_at: datetime
    updated_at: datetime


class IdeaIn(Schema):
    title: str
    description: str = ""
    tags: list[str] = []
    group: str | None = None


class IdeaPatch(Schema):
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    group: str | None = None


def _require_perm(request: HttpRequest, key: str) -> None:
    membership = getattr(request, "workspace_membership", None)
    if membership is None or not membership.effective_permissions.get(key, False):
        raise HttpError(403, f"Permission denied: {key}")


def _out(idea: Idea) -> IdeaOut:
    return IdeaOut(
        id=idea.id,
        title=idea.title,
        description=idea.description,
        tags=idea.tags or [],
        group_id=idea.group_id,
        group=idea.group.name if idea.group else None,
        position=idea.position,
        created_at=idea.created_at,
        updated_at=idea.updated_at,
    )


def _resolve_group(request: HttpRequest, ref: str) -> IdeaGroup:
    """Resolve a column by UUID or by case-insensitive name within the workspace."""
    workspace = require_rest_workspace(request)
    groups = IdeaGroup.objects.filter(workspace=workspace)
    try:
        found = groups.filter(id=uuid.UUID(ref)).first()
    except ValueError:
        found = groups.filter(name__iexact=ref.strip()).first()
    if found is None:
        raise HttpError(422, f"No idea column {ref!r} in this workspace.")
    return found


def _get_idea(request: HttpRequest, idea_id: uuid.UUID) -> Idea:
    workspace = require_rest_workspace(request)
    idea = Idea.objects.select_related("group").filter(id=idea_id, workspace=workspace).first()
    if idea is None:
        raise HttpError(404, "Idea not found.")
    return idea


def _end_of(workspace, group: IdeaGroup | None) -> int:
    top = Idea.objects.filter(workspace=workspace, group=group).aggregate(m=Max("position"))["m"]
    return 0 if top is None else top + 1


def _clean_tags(tags: list[str]) -> list[str]:
    return [t.strip()[:50] for t in tags if t and t.strip()]


@router.get("/groups/", response=list[IdeaGroupOut], summary="List the board's columns")
def list_groups(request):
    enforce_http_rate_limits(request, is_write=False)
    workspace = require_rest_workspace(request)
    groups = IdeaGroup.objects.filter(workspace=workspace).annotate(n=Count("ideas")).order_by("position", "created_at")
    log_audit_entry(request, action="idea.groups.read", target_id=None, status_code=200)
    return [IdeaGroupOut(id=g.id, name=g.name, position=g.position, ideas=g.n) for g in groups]


@router.get("/", response=list[IdeaOut], summary="List ideas, optionally by column or tag")
def list_ideas(request, group: str | None = None, tag: str | None = None):
    enforce_http_rate_limits(request, is_write=False)
    workspace = require_rest_workspace(request)
    qs = Idea.objects.select_related("group").filter(workspace=workspace)
    if group:
        qs = qs.filter(group=_resolve_group(request, group))
    if tag:
        qs = qs.filter(tags__contains=[tag])
    log_audit_entry(request, action="idea.read", target_id=None, status_code=200)
    return [_out(i) for i in qs.order_by("group__position", "position", "-created_at")]


@router.get("/{idea_id}", response=IdeaOut, summary="Retrieve one idea")
def retrieve(request, idea_id: uuid.UUID):
    enforce_http_rate_limits(request, is_write=False)
    idea = _get_idea(request, idea_id)
    log_audit_entry(request, action="idea.read", target_id=idea.id, status_code=200)
    return _out(idea)


@router.post("/", response={201: IdeaOut}, summary="Create an idea")
def create(request, payload: IdeaIn):
    enforce_http_rate_limits(request, is_write=True)
    workspace = require_rest_workspace(request)
    _require_perm(request, "create_posts")
    title = payload.title.strip()
    if not title:
        raise HttpError(422, "title is required.")
    group: IdeaGroup | None
    if payload.group:
        group = _resolve_group(request, payload.group)
    else:
        group = IdeaGroup.objects.filter(workspace=workspace).order_by("position").first()
    blocked = refusal(payload.description or "", workspace.id, group.name if group else "")
    if blocked:
        raise HttpError(409, blocked)
    api_key = getattr(request, "api_key", None)
    author = getattr(api_key, "issued_by", None) or getattr(request, "oauth_user", None)
    with transaction.atomic():
        idea = Idea.objects.create(
            workspace=workspace,
            author=author,
            title=title[:255],
            description=payload.description,
            tags=_clean_tags(payload.tags),
            group=group,
            position=_end_of(workspace, group),
        )
    log_audit_entry(request, action="idea.create", target_id=idea.id, status_code=201)
    return Status(201, _out(_get_idea(request, idea.id)))


@router.patch("/{idea_id}", response=IdeaOut, summary="Update an idea or move it to another column")
def update(request, idea_id: uuid.UUID, payload: IdeaPatch):
    enforce_http_rate_limits(request, is_write=True)
    workspace = require_rest_workspace(request)
    _require_perm(request, "create_posts")
    with transaction.atomic():
        idea = _get_idea(request, idea_id)
        if payload.title is not None:
            if not payload.title.strip():
                raise HttpError(422, "title can't be empty.")
            idea.title = payload.title.strip()[:255]
        if payload.description is not None:
            idea.description = payload.description
        if payload.tags is not None:
            idea.tags = _clean_tags(payload.tags)
        if payload.group is not None:
            group = _resolve_group(request, payload.group)
            if group.id != idea.group_id:
                blocked = refusal(idea.description, workspace.id, group.name)
                if blocked:
                    raise HttpError(409, blocked)
                idea.group = group
                idea.position = _end_of(workspace, group)
        idea.save()
    log_audit_entry(request, action="idea.update", target_id=idea.id, status_code=200)
    return _out(_get_idea(request, idea.id))
