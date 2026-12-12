from django.urls import path

from . import drive_indexer_views, views

app_name = "media_library"

urlpatterns = [
    path("", views.library_index, name="index"),
    path("upload/", views.upload, name="upload"),
    path("search/", views.search, name="search"),
    # Drive Footage Visual Indexer
    path("drive-indexer/", drive_indexer_views.drive_indexer_page, name="drive_indexer"),
    path("drive-indexer/api/status/", drive_indexer_views.drive_indexer_status, name="drive_indexer_status"),
    path("drive-indexer/api/folders/", drive_indexer_views.drive_indexer_folders, name="drive_indexer_folders"),
    path("drive-indexer/api/estimate/", drive_indexer_views.drive_indexer_estimate, name="drive_indexer_estimate"),
    path(
        "drive-indexer/api/estimate/start/",
        drive_indexer_views.drive_indexer_estimate_start,
        name="drive_indexer_estimate_start",
    ),
    path(
        "drive-indexer/api/estimate/<str:estimate_id>/",
        drive_indexer_views.drive_indexer_estimate_status,
        name="drive_indexer_estimate_status",
    ),
    path("drive-indexer/api/jobs/", drive_indexer_views.drive_indexer_jobs_list, name="drive_indexer_jobs_list"),
    path("drive-indexer/api/jobs/start/", drive_indexer_views.drive_indexer_start_job, name="drive_indexer_start_job"),
    path(
        "drive-indexer/api/jobs/<str:job_id>/",
        drive_indexer_views.drive_indexer_job_status,
        name="drive_indexer_job_status",
    ),
    path(
        "drive-indexer/api/jobs/<str:job_id>/cancel/",
        drive_indexer_views.drive_indexer_job_cancel,
        name="drive_indexer_job_cancel",
    ),
    path(
        "drive-indexer/api/jobs/<str:job_id>/resume/",
        drive_indexer_views.drive_indexer_job_resume,
        name="drive_indexer_job_resume",
    ),
    path(
        "drive-indexer/api/jobs/<str:job_id>/resume-colab/",
        drive_indexer_views.drive_indexer_job_resume_colab,
        name="drive_indexer_job_resume_colab",
    ),
    path(
        "drive-indexer/api/jobs/<str:job_id>/sync-colab/",
        drive_indexer_views.drive_indexer_job_sync_colab,
        name="drive_indexer_job_sync_colab",
    ),
    path(
        "drive-indexer/api/jobs/<str:job_id>/colab-status/",
        drive_indexer_views.drive_indexer_job_colab_status,
        name="drive_indexer_job_colab_status",
    ),
    path(
        "drive-indexer/api/colab-notebook/",
        drive_indexer_views.drive_indexer_colab_notebook,
        name="drive_indexer_colab_notebook",
    ),
    path(
        "drive-indexer/api/import-bundle/",
        drive_indexer_views.drive_indexer_import_bundle,
        name="drive_indexer_import_bundle",
    ),
    path("drive-indexer/api/search/", drive_indexer_views.drive_indexer_search, name="drive_indexer_search"),
    path("drive-indexer/thumb/<path:rel_path>", drive_indexer_views.drive_indexer_thumb, name="drive_indexer_thumb"),
    path("drive-indexer/api/import/", drive_indexer_views.drive_indexer_import, name="drive_indexer_import"),
    # Folders
    path("folders/create/", views.folder_create, name="folder_create"),
    path("folders/<uuid:folder_id>/rename/", views.folder_rename, name="folder_rename"),
    path("folders/<uuid:folder_id>/delete/", views.folder_delete, name="folder_delete"),
    # Tags
    path("tags/autocomplete/", views.tag_autocomplete, name="tag_autocomplete"),
    # Assets
    path("<uuid:asset_id>/", views.asset_detail, name="asset_detail"),
    path("<uuid:asset_id>/edit/", views.asset_edit, name="asset_edit"),
    path("<uuid:asset_id>/star/", views.asset_star_toggle, name="asset_star"),
    path("<uuid:asset_id>/tags/", views.asset_update_tags, name="asset_tags"),
    path("<uuid:asset_id>/move/", views.asset_move, name="asset_move"),
    path("<uuid:asset_id>/delete/", views.asset_delete, name="asset_delete"),
    path("<uuid:asset_id>/download/", views.asset_download, name="asset_download"),
    path("<uuid:asset_id>/versions/", views.version_list, name="version_list"),
    path("<uuid:asset_id>/versions/<uuid:version_id>/restore/", views.version_restore, name="version_restore"),
    path("<uuid:asset_id>/processing-status/", views.processing_status, name="processing_status"),
    path("<uuid:asset_id>/preview-proxy/", views.asset_preview_proxy, name="asset_preview_proxy"),
]
