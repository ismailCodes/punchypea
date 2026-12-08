from django.contrib import admin

from .models import Board, BoardEdge, BoardItem, ShotInspiration


@admin.register(Board)
class BoardAdmin(admin.ModelAdmin):
    list_display = ("title", "workspace", "template_key", "parent_board", "is_archived", "updated_at")
    list_filter = ("template_key", "is_archived")
    search_fields = ("title", "description")


@admin.register(BoardItem)
class BoardItemAdmin(admin.ModelAdmin):
    list_display = ("title", "kind", "board", "parent_column", "is_unsorted", "position")
    list_filter = ("kind", "is_unsorted")
    search_fields = ("title",)


@admin.register(BoardEdge)
class BoardEdgeAdmin(admin.ModelAdmin):
    list_display = ("board", "from_item", "to_item", "style", "label")


@admin.register(ShotInspiration)
class ShotInspirationAdmin(admin.ModelAdmin):
    list_display = ("title", "provider", "workspace", "created_at")
    list_filter = ("provider",)
    search_fields = ("title", "source_url")
