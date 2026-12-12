"""Tests for the Drive Footage Visual Indexer integration, Media Library UI/API, and MCP tools."""

from __future__ import annotations

import json
import shutil
import tempfile
from unittest.mock import MagicMock, patch

import pytest
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.credentials.gates import get_feature_gate
from apps.credentials.integrations_registry import (
    get_integration_spec,
    mask_integration_credentials,
)
from apps.credentials.models import ExternalIntegration
from apps.credentials.services import test_integration_connection as run_integration_test
from apps.mcp.tests.test_oauth_auth import (
    _make_user_with_workspace,
    _mint_oauth_token,
    _post,
    _rpc,
    _SecureClient,
)
from apps.media_library.models import MediaAsset
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace

MP4_BYTES = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"


@pytest.fixture
def temp_media_root():
    d = tempfile.mkdtemp(prefix="pp-drive-indexer-test-")
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _mock_httpx_response(status_code: int = 200, *, json_data=None, content: bytes = b"", headers=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = MagicMock(return_value=json_data if json_data is not None else {})
    resp.content = content
    resp.headers = headers or {}
    return resp


@pytest.mark.django_db
def test_footage_indexer_registry_masking_connection_and_gate():
    spec = get_integration_spec("footage_indexer")
    assert spec is not None
    assert spec.required_keys == ("base_url",)

    masked = mask_integration_credentials(
        "footage_indexer",
        {"base_url": "http://host.docker.internal:8765", "api_token": "tok-super-secret-1234"},
    )
    assert masked["base_url"] == "http://host.docker.internal:8765"
    assert masked["api_token"] == "****1234"

    with patch(
        "apps.credentials.services.httpx.get",
        return_value=_mock_httpx_response(200, json_data={"backend": "firebase", "clip_count": 12, "frame_count": 64}),
    ) as mock_get:
        ok, msg = run_integration_test(
            "footage_indexer",
            {"base_url": "http://host.docker.internal:8765", "api_token": "secret"},
        )
    assert ok is True
    assert "firebase" in msg
    assert "12 clips" in msg
    assert mock_get.call_args.kwargs["headers"] == {"Authorization": "Bearer secret"}

    org = Organization.objects.create(name="Gate Org")
    gate_before = get_feature_gate(org, "drive_footage_indexer")
    assert gate_before["allowed"] is False

    ExternalIntegration.objects.create(
        organization=org,
        provider=ExternalIntegration.Provider.FOOTAGE_INDEXER,
        credentials={"base_url": "http://host.docker.internal:8765"},
    )
    gate_after = get_feature_gate(org, "drive_footage_indexer")
    assert gate_after["allowed"] is True


@pytest.mark.django_db
def test_drive_indexer_views_and_import(temp_media_root):
    user = User.objects.create_user(
        email="editor@example.com",
        password="testpass123",
        tos_accepted_at=timezone.now(),
    )
    org = Organization.objects.create(name="Studio Org")
    workspace = Workspace.objects.create(organization=org, name="Studio WS")
    OrgMembership.objects.create(organization=org, user=user, org_role=OrgMembership.OrgRole.OWNER)
    WorkspaceMembership.objects.create(
        workspace=workspace, user=user, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )

    client = Client()
    client.force_login(user)

    page_url = reverse("media_library:drive_indexer", kwargs={"workspace_id": workspace.id})
    gated_resp = client.get(page_url)
    assert gated_resp.status_code == 200
    assert b"Configure Drive Footage Visual Indexer" in gated_resp.content

    ExternalIntegration.objects.create(
        organization=org,
        provider=ExternalIntegration.Provider.FOOTAGE_INDEXER,
        credentials={"base_url": "http://host.docker.internal:8765", "api_token": "tok"},
    )
    ready_resp = client.get(page_url)
    assert ready_resp.status_code == 200
    assert b"drive-indexer-root" in ready_resp.content
    assert b"di-select-all-bar" in ready_resp.content
    assert b"di-estimate-loading" in ready_resp.content
    assert b"di-tab-btn-jobs" in ready_resp.content
    assert b"di-tab-btn-colab" in ready_resp.content
    assert b"Stop Indexing" in ready_resp.content
    assert b"bg-red-600" in ready_resp.content
    assert b"js/drive-indexer.js" in ready_resp.content

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(
            200,
            json_data={
                "folder": {"id": "root", "name": "My Drive"},
                "breadcrumbs": [{"id": "root", "name": "My Drive"}],
                "child_folders": [{"id": "fld1", "name": "city_broll"}],
                "direct_video_count": 0,
            },
        ),
    ):
        folders_resp = client.get(reverse("media_library:drive_indexer_folders", kwargs={"workspace_id": workspace.id}))
    assert folders_resp.status_code == 200
    assert folders_resp.json()["child_folders"][0]["name"] == "city_broll"

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(
            200,
            json_data={"total_videos": 65, "estimated_frames": 65, "firestore_writes": 132},
        ),
    ):
        est_resp = client.post(
            reverse("media_library:drive_indexer_estimate", kwargs={"workspace_id": workspace.id}),
            data=json.dumps({"folder_ids": ["fld1"], "mode": "fast"}),
            content_type="application/json",
        )
    assert est_resp.status_code == 200
    assert est_resp.json()["total_videos"] == 65

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(
            200,
            json_data={"estimate_id": "est123", "status": "scanning", "folders_scanned": 0, "videos_found": 0},
        ),
    ):
        est_start_resp = client.post(
            reverse("media_library:drive_indexer_estimate_start", kwargs={"workspace_id": workspace.id}),
            data=json.dumps({"folder_ids": ["fld1"], "mode": "balanced"}),
            content_type="application/json",
        )
    assert est_start_resp.status_code == 200
    assert est_start_resp.json()["estimate_id"] == "est123"

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(
            200,
            json_data={
                "estimate_id": "est123",
                "status": "completed",
                "folders_scanned": 5,
                "videos_found": 65,
                "result": {"total_videos": 65, "estimated_frames": 300},
            },
        ),
    ):
        est_poll_resp = client.get(
            reverse(
                "media_library:drive_indexer_estimate_status",
                kwargs={"workspace_id": workspace.id, "estimate_id": "est123"},
            )
        )
    assert est_poll_resp.status_code == 200
    assert est_poll_resp.json()["status"] == "completed"
    assert est_poll_resp.json()["result"]["total_videos"] == 65

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(200, json_data={"jobs": [{"job_id": "j1", "status": "paused"}]}),
    ):
        jobs_resp = client.get(reverse("media_library:drive_indexer_jobs_list", kwargs={"workspace_id": workspace.id}))
    assert jobs_resp.status_code == 200
    assert jobs_resp.json()["jobs"][0]["job_id"] == "j1"

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(200, json_data={"job_id": "j1", "status": "scanning"}),
    ):
        resume_resp = client.post(
            reverse("media_library:drive_indexer_job_resume", kwargs={"workspace_id": workspace.id, "job_id": "j1"})
        )
    assert resume_resp.status_code == 200
    assert resume_resp.json()["status"] == "scanning"

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(
            200,
            json_data={"ok": True, "colab_url": "https://colab.research.google.com/drive/nb1", "skipped_existing": 37},
        ),
    ):
        rc_resp = client.post(
            reverse(
                "media_library:drive_indexer_job_resume_colab",
                kwargs={"workspace_id": workspace.id, "job_id": "j1"},
            )
        )
    assert rc_resp.status_code == 200
    assert rc_resp.json()["colab_url"] == "https://colab.research.google.com/drive/nb1"

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(
            200,
            json_data={"ok": True, "clips_imported": 959, "frames_imported": 3900, "job": {"status": "completed"}},
        ),
    ):
        sc_resp = client.post(
            reverse(
                "media_library:drive_indexer_job_sync_colab",
                kwargs={"workspace_id": workspace.id, "job_id": "j1"},
            )
        )
    assert sc_resp.status_code == 200
    assert sc_resp.json()["clips_imported"] == 959

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(
            200,
            json_data={
                "colab_state": "running",
                "bundle_ready": False,
                "source": "progress.json",
                "job": {"job_id": "j1", "status": "running"},
            },
        ),
    ):
        cs_resp = client.get(
            reverse(
                "media_library:drive_indexer_job_colab_status",
                kwargs={"workspace_id": workspace.id, "job_id": "j1"},
            )
        )
    assert cs_resp.status_code == 200
    assert cs_resp.json()["colab_state"] == "running"

    with patch(
        "apps.media_library.footage_indexer.httpx.get",
        return_value=_mock_httpx_response(200, content=b'{"nbformat": 4, "cells": []}'),
    ):
        nb_resp = client.get(
            reverse("media_library:drive_indexer_colab_notebook", kwargs={"workspace_id": workspace.id}),
            {"job_id": "j1", "mode": "balanced"},
        )
    assert nb_resp.status_code == 200
    assert "footage_indexer_colab_j1.ipynb" in nb_resp["Content-Disposition"]

    with patch(
        "apps.media_library.footage_indexer.httpx.post",
        return_value=_mock_httpx_response(200, json_data={"ok": True, "clips_imported": 3, "frames_imported": 12}),
    ):
        imp_bundle_resp = client.post(
            reverse("media_library:drive_indexer_import_bundle", kwargs={"workspace_id": workspace.id}),
            data=b"PK\x03\x04MOCKZIP",
            content_type="application/zip",
        )
    assert imp_bundle_resp.status_code == 200
    assert imp_bundle_resp.json()["clips_imported"] == 3

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(
            200,
            json_data={
                "query": "rainy crosswalk",
                "backend": "firebase",
                "latency_ms": 6.2,
                "hits": [
                    {
                        "drive_file_id": "drv_1",
                        "clip_name": "CLIP_0001.MP4",
                        "folder_path": "footage/city_broll",
                        "timestamp_s": 0.25,
                        "frame_idx": 6,
                        "score": 0.183,
                        "thumb_rel_path": "drv_1/t_000250.jpg",
                        "thumb_url": "/api/thumb/drv_1/t_000250.jpg",
                        "drive_url": "https://drive.google.com/file/d/drv_1/view",
                    }
                ],
            },
        ),
    ):
        search_resp = client.post(
            reverse("media_library:drive_indexer_search", kwargs={"workspace_id": workspace.id}),
            data=json.dumps({"query": "rainy crosswalk"}),
            content_type="application/json",
        )
    assert search_resp.status_code == 200
    hit = search_resp.json()["hits"][0]
    expected_thumb_url = reverse(
        "media_library:drive_indexer_thumb",
        kwargs={"workspace_id": workspace.id, "rel_path": "drv_1/t_000250.jpg"},
    )
    assert hit["thumb_url"] == expected_thumb_url

    with patch(
        "apps.media_library.footage_indexer.httpx.get",
        return_value=_mock_httpx_response(200, content=b"\xff\xd8\xff\xe0JPEG"),
    ):
        thumb_resp = client.get(expected_thumb_url)
    assert thumb_resp.status_code == 200
    assert thumb_resp["Content-Type"] == "image/jpeg"

    with (
        override_settings(MEDIA_ROOT=temp_media_root),
        patch(
            "apps.media_library.footage_indexer.httpx.get",
            return_value=_mock_httpx_response(
                200,
                content=MP4_BYTES,
                headers={"X-Drive-Filename": "CLIP_0001.MP4", "Content-Type": "video/mp4"},
            ),
        ),
        patch("apps.media_library.tasks.process_media_asset", return_value=None),
    ):
        imp_resp = client.post(
            reverse("media_library:drive_indexer_import", kwargs={"workspace_id": workspace.id}),
            data=json.dumps({"drive_file_id": "drv_1", "title": "Rainy Crosswalk"}),
            content_type="application/json",
        )
    assert imp_resp.status_code == 201
    assert imp_resp.json()["filename"] == "CLIP_0001.MP4"
    assert MediaAsset.objects.filter(workspace=workspace, filename="CLIP_0001.MP4").exists()


@pytest.mark.django_db
def test_mcp_drive_footage_tools(temp_media_root):
    user, workspace, _account = _make_user_with_workspace(
        "mcp-footage@example.com", WorkspaceMembership.WorkspaceRole.OWNER
    )
    org = workspace.organization
    ExternalIntegration.objects.create(
        organization=org,
        provider=ExternalIntegration.Provider.FOOTAGE_INDEXER,
        credentials={"base_url": "http://host.docker.internal:8765"},
    )
    client = _SecureClient(HTTP_AUTHORIZATION=f"Bearer {_mint_oauth_token(user)}")

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(
            200,
            json_data={"backend": "firebase", "clip_count": 3, "frame_count": 3},
        ),
    ):
        status_code, status_body = _post(
            client, _rpc("tools/call", {"name": "get_drive_indexer_status", "arguments": {}})
        )
    assert status_code == 200
    status_payload = json.loads(status_body["result"]["content"][0]["text"])
    assert status_payload["backend"] == "firebase"

    with patch(
        "apps.media_library.footage_indexer.httpx.request",
        return_value=_mock_httpx_response(
            200,
            json_data={"query": "yellow cab", "backend": "firebase", "hits": [{"drive_file_id": "d_cab"}]},
        ),
    ):
        search_code, search_body = _post(
            client,
            _rpc("tools/call", {"name": "search_drive_footage", "arguments": {"query": "yellow cab", "top_k": 5}}),
        )
    assert search_code == 200
    search_payload = json.loads(search_body["result"]["content"][0]["text"])
    assert search_payload["hits"][0]["drive_file_id"] == "d_cab"

    with (
        override_settings(MEDIA_ROOT=temp_media_root),
        patch(
            "apps.media_library.footage_indexer.httpx.get",
            return_value=_mock_httpx_response(
                200,
                content=MP4_BYTES,
                headers={"X-Drive-Filename": "CAB_0001.MP4", "Content-Type": "video/mp4"},
            ),
        ),
        patch("apps.media_library.tasks.process_media_asset", return_value=None),
    ):
        imp_code, imp_body = _post(
            client,
            _rpc(
                "tools/call",
                {"name": "import_drive_clip_to_media", "arguments": {"drive_file_id": "d_cab"}},
            ),
        )
    assert imp_code == 200
    imp_payload = json.loads(imp_body["result"]["content"][0]["text"])
    assert imp_payload["filename"] == "CAB_0001.MP4"
    assert MediaAsset.objects.filter(workspace=workspace, filename="CAB_0001.MP4").exists()
