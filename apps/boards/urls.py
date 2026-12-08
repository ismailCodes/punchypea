from django.urls import path

from . import views

app_name = "boards"

urlpatterns = [
    path("", views.board_list, name="board_list"),
    path("create/", views.board_create, name="board_create"),
    path("ideas/<uuid:idea_id>/open/", views.idea_open_canvas, name="idea_open_canvas"),
    path("shots/search/", views.shot_search, name="shot_search"),
    path("shots/clip/", views.shot_clip, name="shot_clip"),
    path("shots/library/", views.shot_library, name="shot_library"),
    path("<uuid:board_id>/", views.board_detail, name="board_detail"),
    path("<uuid:board_id>/state/", views.board_state, name="board_state"),
    path("<uuid:board_id>/update/", views.board_update, name="board_update"),
    path("<uuid:board_id>/delete/", views.board_delete, name="board_delete"),
    path("<uuid:board_id>/snapshot/", views.board_snapshot, name="board_snapshot"),
    path("<uuid:board_id>/promote/", views.promote_to_post, name="promote_to_post"),
    path("<uuid:board_id>/items/", views.item_create, name="item_create"),
    path("<uuid:board_id>/items/<uuid:item_id>/", views.item_update, name="item_update"),
    path(
        "<uuid:board_id>/items/<uuid:item_id>/extract-palette/", views.item_extract_palette, name="item_extract_palette"
    ),
    path("<uuid:board_id>/edges/", views.edge_create, name="edge_create"),
    path("<uuid:board_id>/edges/<uuid:edge_id>/", views.edge_delete, name="edge_delete"),
]
