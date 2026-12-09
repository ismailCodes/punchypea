"""Visual Canvas & Shot Inspiration models (apps.boards).

Models:
    Board - Workspace-scoped freeform 2D canvas, optionally nested under a parent board or linked to an Idea.
    BoardItem - Canvas cards (note, column, checklist, image, shot_ref, link, swatch, subboard).
    BoardEdge - Visual SVG connector arrows linking items inside a Board.
    ShotInspiration - Reusable workspace library of clipped shot frames and cinematography notes.
"""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.common.managers import WorkspaceScopedManager
from apps.common.validators import validate_hex_color


class Board(models.Model):
    """A freeform 2D spatial canvas scoped to a workspace."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="boards",
    )
    parent_board = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="subboards",
    )
    idea = models.ForeignKey(
        "composer.Idea",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="boards",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_boards",
    )

    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    template_key = models.CharField(max_length=64, blank=True, default="")
    viewport_json = models.JSONField(default=dict, blank=True)
    is_archived = models.BooleanField(default=False, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = WorkspaceScopedManager()

    class Meta:
        db_table = "boards_board"
        ordering = ["-updated_at", "-created_at"]
        indexes = [
            models.Index(fields=["workspace", "is_archived", "-updated_at"]),
            models.Index(fields=["parent_board"]),
        ]

    def __str__(self):
        return f"Board({self.title})"

    def clean(self):
        super().clean()
        if self.parent_board_id:
            if self.parent_board_id == self.id:
                raise ValidationError("A board cannot be its own parent.")
            if self.parent_board and self.parent_board.workspace_id != self.workspace_id:
                raise ValidationError("Parent board must belong to the same workspace.")
            seen = {self.id} if self.id else set()
            curr = self.parent_board
            depth = 0
            while curr is not None:
                if curr.id in seen:
                    raise ValidationError("Board hierarchy cannot contain cycles.")
                seen.add(curr.id)
                depth += 1
                if depth > 12:
                    raise ValidationError("Board nesting depth limit exceeded.")
                curr = curr.parent_board
        if self.idea_id and self.idea and self.idea.workspace_id != self.workspace_id:
            raise ValidationError("Linked idea must belong to the same workspace.")

    def ancestors(self) -> list["Board"]:
        """Return ordered ancestor boards from root down to immediate parent."""
        chain: list[Board] = []
        seen = {self.id}
        curr = self.parent_board
        while curr is not None and curr.id not in seen:
            seen.add(curr.id)
            chain.append(curr)
            curr = curr.parent_board
        chain.reverse()
        return chain


class BoardItem(models.Model):
    """A card, column, media item, shot reference, swatch, or sub-board portal on a Board."""

    class Kind(models.TextChoices):
        NOTE = "note", "Note"
        COLUMN = "column", "Column"
        CHECKLIST = "checklist", "Checklist"
        IMAGE = "image", "Image"
        SHOT_REF = "shot_ref", "Shot Reference"
        LINK = "link", "Link"
        SWATCH = "swatch", "Color Swatch"
        SUBBOARD = "subboard", "Sub-Board"
        STYLE_BRIEF = "style_brief", "Style Brief"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    board = models.ForeignKey(
        Board,
        on_delete=models.CASCADE,
        related_name="items",
    )
    kind = models.CharField(
        max_length=24,
        choices=Kind.choices,
        default=Kind.NOTE,
        db_index=True,
    )
    parent_column = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="column_items",
    )
    target_board = models.ForeignKey(
        Board,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="portal_items",
    )
    media_asset = models.ForeignKey(
        "media_library.MediaAsset",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="board_items",
    )

    title = models.CharField(max_length=255, blank=True, default="")
    position = models.PositiveIntegerField(default=0)
    x = models.FloatField(default=80.0)
    y = models.FloatField(default=80.0)
    width = models.FloatField(default=280.0)
    height = models.FloatField(default=180.0)
    z_index = models.IntegerField(default=1)
    color = models.CharField(max_length=7, blank=True, default="", validators=[validate_hex_color])
    is_unsorted = models.BooleanField(default=False, db_index=True)
    payload_json = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "boards_board_item"
        ordering = ["position", "z_index", "created_at"]
        indexes = [
            models.Index(fields=["board", "is_unsorted"]),
            models.Index(fields=["parent_column", "position"]),
        ]

    def __str__(self):
        return f"BoardItem({self.kind}): {self.title or str(self.id)[:8]}"

    def clean(self):
        super().clean()
        if self.parent_column_id:
            if self.parent_column_id == self.id:
                raise ValidationError("An item cannot be inside itself.")
            if self.parent_column and self.parent_column.board_id != self.board_id:
                raise ValidationError("Parent column must belong to the same board.")
            if self.parent_column and self.parent_column.kind != self.Kind.COLUMN:
                raise ValidationError("Parent item must have kind='column'.")
        if self.target_board_id:
            if self.target_board_id == self.board_id:
                raise ValidationError("A sub-board item cannot point to its own board.")
            if self.target_board and self.target_board.workspace_id != self.board.workspace_id:
                raise ValidationError("Sub-board target must belong to the same workspace.")
        if self.media_asset_id and self.media_asset:
            ws = self.board.workspace
            asset = self.media_asset
            if asset.organization_id != ws.organization_id or (
                asset.workspace_id is not None and asset.workspace_id != ws.id
            ):
                raise ValidationError("Media asset must belong to this workspace or its organization shared library.")


class BoardEdge(models.Model):
    """A directed SVG connector arrow between two items on a Board."""

    class Style(models.TextChoices):
        CURVED = "curved", "Curved"
        SOLID = "solid", "Straight"
        DASHED = "dashed", "Dashed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    board = models.ForeignKey(
        Board,
        on_delete=models.CASCADE,
        related_name="edges",
    )
    from_item = models.ForeignKey(
        BoardItem,
        on_delete=models.CASCADE,
        related_name="outgoing_edges",
    )
    to_item = models.ForeignKey(
        BoardItem,
        on_delete=models.CASCADE,
        related_name="incoming_edges",
    )
    label = models.CharField(max_length=120, blank=True, default="")
    style = models.CharField(max_length=16, choices=Style.choices, default=Style.CURVED)
    color = models.CharField(max_length=7, blank=True, default="#4F46E5", validators=[validate_hex_color])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "boards_board_edge"
        ordering = ["created_at"]

    def __str__(self):
        return f"BoardEdge({self.from_item_id} -> {self.to_item_id})"

    def clean(self):
        super().clean()
        if self.from_item_id == self.to_item_id:
            raise ValidationError("Cannot connect an item to itself.")
        if self.from_item_id and self.from_item.board_id != self.board_id:
            raise ValidationError("Source item must belong to the same board.")
        if self.to_item_id and self.to_item.board_id != self.board_id:
            raise ValidationError("Target item must belong to the same board.")


class ShotInspiration(models.Model):
    """Saved shot reference with cinematography metadata."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="shot_inspirations",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="shot_inspirations",
    )
    provider = models.CharField(max_length=40, default="custom", db_index=True)
    external_id = models.CharField(max_length=128, blank=True, default="")
    title = models.CharField(max_length=255)
    source_url = models.URLField(max_length=500, blank=True, default="")
    image_url = models.URLField(max_length=500, blank=True, default="")
    media_asset = models.ForeignKey(
        "media_library.MediaAsset",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="shot_inspirations",
    )
    palette_json = models.JSONField(default=list, blank=True)
    metadata_json = models.JSONField(default=dict, blank=True)
    tags = models.JSONField(default=list, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = WorkspaceScopedManager()

    class Meta:
        db_table = "boards_shot_inspiration"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["workspace", "provider", "-created_at"]),
        ]

    def __str__(self):
        return f"ShotInspiration({self.provider}): {self.title[:50]}"
