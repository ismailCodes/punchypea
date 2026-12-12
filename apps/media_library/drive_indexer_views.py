"""Views for the Drive Footage Visual Indexer embedded in PunchyPea Media Library."""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.credentials.gates import get_feature_gate
from apps.members.decorators import require_permission

from .footage_indexer import (
    FootageIndexerClient,
    FootageIndexerError,
    get_footage_indexer_client,
    import_drive_clip_to_workspace,
)
from .models import MediaFolder


def _get_workspace_or_404(request, workspace_id):
    if not request.workspace or str(request.workspace.id) != str(workspace_id):
        raise Http404
    return request.workspace


def _require_client(request, workspace) -> tuple[FootageIndexerClient | None, JsonResponse | None]:
    client = get_footage_indexer_client(workspace.organization)
    if client is None:
        gate = get_feature_gate(
            workspace.organization,
            "drive_footage_indexer",
            user=request.user,
            return_url=request.get_full_path(),
        )
        return None, JsonResponse(
            {
                "error": "Drive Footage Visual Indexer is not configured.",
                "settings_url": gate.get("settings_url", ""),
            },
            status=400,
        )
    return client, None


def _parse_json_body(request) -> dict[str, Any]:
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid JSON request body.") from exc
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object.")
    return payload


@login_required
@require_GET
def drive_indexer_page(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    return_url = request.get_full_path()
    gate = get_feature_gate(
        workspace.organization,
        "drive_footage_indexer",
        user=request.user,
        return_url=return_url,
    )
    return render(
        request,
        "media_library/drive_indexer.html",
        {
            "workspace": workspace,
            "settings_active": "media",
            "gate": gate,
        },
    )


@login_required
@require_GET
def drive_indexer_status(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        return JsonResponse(client.get_status())
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_GET
def drive_indexer_folders(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    parent_id = (request.GET.get("parent_id") or "root").strip() or "root"
    try:
        return JsonResponse(client.list_folders(parent_id=parent_id))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_POST
def drive_indexer_estimate(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        body = _parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    folder_ids = [str(fid) for fid in (body.get("folder_ids") or []) if str(fid).strip()]
    if not folder_ids:
        return JsonResponse({"error": "Select at least one Drive folder."}, status=400)
    mode = str(body.get("mode") or "balanced")
    step_s = float(body.get("step_s") or 3.0)
    try:
        return JsonResponse(client.estimate(folder_ids=folder_ids, mode=mode, step_s=step_s))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_POST
def drive_indexer_estimate_start(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        body = _parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    folder_ids = [str(fid) for fid in (body.get("folder_ids") or []) if str(fid).strip()]
    if not folder_ids:
        return JsonResponse({"error": "Select at least one Drive folder."}, status=400)
    mode = str(body.get("mode") or "balanced")
    step_s = float(body.get("step_s") or 3.0)
    try:
        return JsonResponse(client.start_estimate(folder_ids=folder_ids, mode=mode, step_s=step_s))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_GET
def drive_indexer_estimate_status(request, workspace_id, estimate_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        return JsonResponse(client.get_estimate(estimate_id))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_permission("upload_media")
@require_POST
def drive_indexer_start_job(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        body = _parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    folder_ids = [str(fid) for fid in (body.get("folder_ids") or []) if str(fid).strip()]
    if not folder_ids:
        return JsonResponse({"error": "Select at least one Drive folder."}, status=400)
    folder_names = [str(n) for n in (body.get("folder_names") or []) if str(n).strip()]
    mode = str(body.get("mode") or "balanced")
    step_s = float(body.get("step_s") or 3.0)
    max_clips = body.get("max_clips")
    try:
        return JsonResponse(
            client.start_job(
                folder_ids=folder_ids,
                mode=mode,
                step_s=step_s,
                max_clips=int(max_clips) if max_clips is not None else None,
                folder_names=folder_names or None,
            )
        )
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_GET
def drive_indexer_jobs_list(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        return JsonResponse(client.list_jobs())
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_GET
def drive_indexer_job_status(request, workspace_id, job_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        return JsonResponse(client.get_job(job_id))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_permission("upload_media")
@require_POST
def drive_indexer_job_cancel(request, workspace_id, job_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        return JsonResponse(client.cancel_job(job_id))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_permission("upload_media")
@require_POST
def drive_indexer_job_resume(request, workspace_id, job_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        return JsonResponse(client.resume_job(job_id))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_permission("upload_media")
@require_POST
def drive_indexer_job_resume_colab(request, workspace_id, job_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        return JsonResponse(client.resume_job_on_colab(job_id))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_permission("upload_media")
@require_POST
def drive_indexer_job_sync_colab(request, workspace_id, job_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        return JsonResponse(client.sync_job_from_colab(job_id))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_GET
def drive_indexer_job_colab_status(request, workspace_id, job_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        return JsonResponse(client.get_colab_status(job_id))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_GET
def drive_indexer_colab_notebook(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client = get_footage_indexer_client(workspace.organization)
    if client is None:
        raise Http404
    job_id = (request.GET.get("job_id") or "").strip()
    raw_ids = (request.GET.get("folder_ids") or "").split(",")
    raw_names = (request.GET.get("folder_names") or "").split(",")
    folder_ids = [x.strip() for x in raw_ids if x.strip()]
    folder_names = [x.strip() for x in raw_names if x.strip()]
    mode = (request.GET.get("mode") or "balanced").strip() or "balanced"
    step_s = float(request.GET.get("step_s") or 3.0)
    try:
        nb_bytes = client.fetch_colab_notebook(
            folder_ids=folder_ids,
            folder_names=folder_names,
            mode=mode,
            step_s=step_s,
            job_id=job_id,
        )
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    fname = f"footage_indexer_colab_{job_id}.ipynb" if job_id else "footage_indexer_colab.ipynb"
    resp = HttpResponse(nb_bytes, content_type="application/x-ipynb+json")
    resp["Content-Disposition"] = f'attachment; filename="{fname}"'
    return resp


@login_required
@require_permission("upload_media")
@require_POST
def drive_indexer_import_bundle(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    uploaded = request.FILES.get("bundle")
    zip_bytes = uploaded.read() if uploaded is not None else bytes(request.body or b"")
    if not zip_bytes:
        return JsonResponse({"error": "Select a footage_index_bundle.zip file first."}, status=400)
    try:
        return JsonResponse(client.import_bundle(zip_bytes))
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)


@login_required
@require_POST
def drive_indexer_search(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    client, err_resp = _require_client(request, workspace)
    if err_resp is not None or client is None:
        return err_resp
    try:
        body = _parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    query = str(body.get("query") or "").strip()
    if not query:
        return JsonResponse({"error": "Search query is required."}, status=400)
    top_k = int(body.get("top_k") or 12)
    folder_filter = str(body.get("folder_filter") or "").strip() or None
    use_firestore_knn = bool(body.get("use_firestore_knn", False))

    try:
        res = client.search(
            query=query,
            top_k=top_k,
            folder_filter=folder_filter,
            use_firestore_knn=use_firestore_knn,
        )
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)

    for hit in res.get("hits") or []:
        rel = str(hit.get("thumb_rel_path") or "").lstrip("/")
        if rel:
            hit["thumb_url"] = reverse(
                "media_library:drive_indexer_thumb",
                kwargs={"workspace_id": workspace.id, "rel_path": rel},
            )
    return JsonResponse(res)


@login_required
@require_GET
def drive_indexer_thumb(request, workspace_id, rel_path):
    workspace = _get_workspace_or_404(request, workspace_id)
    client = get_footage_indexer_client(workspace.organization)
    if client is None:
        raise Http404
    try:
        img_bytes = client.fetch_thumb(rel_path)
    except FootageIndexerError as exc:
        raise Http404 from exc
    return HttpResponse(img_bytes, content_type="image/jpeg")


@login_required
@require_permission("upload_media")
@require_POST
def drive_indexer_import(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    try:
        body = _parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    drive_file_id = str(body.get("drive_file_id") or "").strip()
    if not drive_file_id:
        return JsonResponse({"error": "drive_file_id is required."}, status=400)

    folder = None
    folder_id = str(body.get("folder_id") or "").strip()
    if folder_id:
        folder = MediaFolder.objects.filter(id=folder_id, workspace=workspace).first()

    raw_tags = body.get("tags")
    tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else None

    try:
        asset = import_drive_clip_to_workspace(
            organization=workspace.organization,
            workspace=workspace,
            user=request.user,
            drive_file_id=drive_file_id,
            folder=folder,
            title=str(body.get("title") or "").strip(),
            tags=tags,
        )
    except FootageIndexerError as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    except Exception as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse(
        {
            "ok": True,
            "id": str(asset.id),
            "filename": asset.filename,
            "detail_url": reverse(
                "media_library:asset_detail",
                kwargs={"workspace_id": workspace.id, "asset_id": asset.id},
            ),
        },
        status=201,
    )
