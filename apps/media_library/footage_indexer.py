"""HTTP client & Media Library importer for the Drive Footage Visual Indexer sidecar."""

from __future__ import annotations

import logging
import urllib.parse
from typing import Any

import httpx
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.credentials.integrations_registry import resolve_integration_credentials

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 15.0
STREAM_TIMEOUT_S = 120.0


class FootageIndexerError(RuntimeError):
    """Raised when the Drive Footage Indexer sidecar returns an error or is unreachable."""


class FootageIndexerClient:
    """Thin typed HTTP client for the SigLIP 2 + Firebase Footage Indexer sidecar."""

    def __init__(self, base_url: str, api_token: str = "") -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.api_token = api_token.strip()

    def _headers(self) -> dict[str, str]:
        if self.api_token:
            return {"Authorization": f"Bearer {self.api_token}"}
        return {}

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            resp = httpx.request(
                method,
                url,
                headers=self._headers(),
                params=params,
                json=json_body,
                timeout=timeout,
            )
        except httpx.RequestError as exc:
            raise FootageIndexerError(f"Could not reach Footage Indexer at {self.base_url}: {exc}") from exc

        if resp.status_code >= 400:
            detail = f"HTTP {resp.status_code}"
            try:
                payload = resp.json()
                if isinstance(payload, dict) and payload.get("detail"):
                    detail = str(payload["detail"])
            except ValueError:
                pass
            raise FootageIndexerError(f"Footage Indexer error ({resp.status_code}): {detail}")

        try:
            data = resp.json()
        except ValueError as exc:
            raise FootageIndexerError("Footage Indexer returned invalid JSON.") from exc
        if not isinstance(data, dict):
            raise FootageIndexerError("Footage Indexer returned unexpected response shape.")
        return data

    def get_status(self) -> dict[str, Any]:
        return self._request_json("GET", "/api/status")

    def list_folders(self, parent_id: str = "root") -> dict[str, Any]:
        return self._request_json("GET", "/api/drive/folders", params={"parent_id": parent_id})

    def estimate(self, folder_ids: list[str], mode: str = "balanced", step_s: float = 3.0) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/api/estimate",
            json_body={"folder_ids": folder_ids, "mode": mode, "step_s": step_s},
            timeout=120.0,
        )

    def start_estimate(self, folder_ids: list[str], mode: str = "balanced", step_s: float = 3.0) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/api/estimate/start",
            json_body={"folder_ids": folder_ids, "mode": mode, "step_s": step_s},
            timeout=30.0,
        )

    def get_estimate(self, estimate_id: str) -> dict[str, Any]:
        safe_id = urllib.parse.quote(estimate_id, safe="")
        return self._request_json("GET", f"/api/estimate/{safe_id}")

    def start_job(
        self,
        folder_ids: list[str],
        mode: str = "balanced",
        step_s: float = 3.0,
        max_clips: int | None = None,
        folder_names: list[str] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"folder_ids": folder_ids, "mode": mode, "step_s": step_s}
        if max_clips is not None:
            body["max_clips"] = max_clips
        if folder_names:
            body["folder_names"] = folder_names
        return self._request_json("POST", "/api/jobs/start", json_body=body, timeout=30.0)

    def list_jobs(self) -> dict[str, Any]:
        return self._request_json("GET", "/api/jobs")

    def get_job(self, job_id: str) -> dict[str, Any]:
        safe_id = urllib.parse.quote(job_id, safe="")
        return self._request_json("GET", f"/api/jobs/{safe_id}")

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        safe_id = urllib.parse.quote(job_id, safe="")
        return self._request_json("POST", f"/api/jobs/{safe_id}/cancel")

    def resume_job(self, job_id: str) -> dict[str, Any]:
        safe_id = urllib.parse.quote(job_id, safe="")
        return self._request_json("POST", f"/api/jobs/{safe_id}/resume", timeout=30.0)

    def resume_job_on_colab(self, job_id: str) -> dict[str, Any]:
        safe_id = urllib.parse.quote(job_id, safe="")
        return self._request_json("POST", f"/api/jobs/{safe_id}/resume-colab", timeout=30.0)

    def sync_job_from_colab(self, job_id: str) -> dict[str, Any]:
        safe_id = urllib.parse.quote(job_id, safe="")
        return self._request_json("POST", f"/api/jobs/{safe_id}/sync-colab", timeout=STREAM_TIMEOUT_S)

    def get_colab_status(self, job_id: str) -> dict[str, Any]:
        safe_id = urllib.parse.quote(job_id, safe="")
        return self._request_json("GET", f"/api/jobs/{safe_id}/colab-status", timeout=30.0)

    def fetch_colab_notebook(
        self,
        *,
        folder_ids: list[str],
        folder_names: list[str],
        mode: str = "balanced",
        step_s: float = 3.0,
        job_id: str = "",
    ) -> bytes:
        url = f"{self.base_url}/api/colab/notebook"
        params = {
            "folder_ids": ",".join(folder_ids),
            "folder_names": ",".join(folder_names),
            "mode": mode,
            "step_s": str(step_s),
        }
        if job_id:
            params["job_id"] = job_id
        try:
            resp = httpx.get(url, headers=self._headers(), params=params, timeout=DEFAULT_TIMEOUT_S)
        except httpx.RequestError as exc:
            raise FootageIndexerError(f"Could not reach Footage Indexer at {self.base_url}: {exc}") from exc
        if resp.status_code != 200:
            raise FootageIndexerError(f"Failed to download Colab notebook ({resp.status_code}).")
        return resp.content

    def import_bundle(self, zip_bytes: bytes) -> dict[str, Any]:
        url = f"{self.base_url}/api/import-bundle"
        headers = {**self._headers(), "Content-Type": "application/zip"}
        try:
            resp = httpx.post(url, headers=headers, content=zip_bytes, timeout=STREAM_TIMEOUT_S)
        except httpx.RequestError as exc:
            raise FootageIndexerError(f"Bundle import failed: {exc}") from exc
        if resp.status_code >= 400:
            detail = f"HTTP {resp.status_code}"
            try:
                payload = resp.json()
                if isinstance(payload, dict) and payload.get("detail"):
                    detail = str(payload["detail"])
            except ValueError:
                pass
            raise FootageIndexerError(f"Bundle import error ({resp.status_code}): {detail}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise FootageIndexerError("Bundle import returned invalid JSON.") from exc
        if not isinstance(data, dict):
            raise FootageIndexerError("Bundle import returned unexpected payload.")
        return data

    def search(
        self,
        query: str,
        top_k: int = 12,
        folder_filter: str | None = None,
        use_firestore_knn: bool = False,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "query": query,
            "top_k": top_k,
            "use_firestore_knn": use_firestore_knn,
        }
        if folder_filter:
            body["folder_filter"] = folder_filter
        return self._request_json("POST", "/api/search", json_body=body, timeout=30.0)

    def fetch_thumb(self, rel_path: str) -> bytes:
        clean_rel = "/".join(urllib.parse.quote(part, safe="") for part in rel_path.lstrip("/").split("/"))
        url = f"{self.base_url}/api/thumb/{clean_rel}"
        try:
            resp = httpx.get(url, headers=self._headers(), timeout=DEFAULT_TIMEOUT_S)
        except httpx.RequestError as exc:
            raise FootageIndexerError(f"Thumbnail fetch failed: {exc}") from exc
        if resp.status_code != 200:
            raise FootageIndexerError(f"Thumbnail not found ({resp.status_code}).")
        return resp.content

    def download_clip_bytes(self, drive_file_id: str) -> tuple[str, str, bytes]:
        """Stream a Drive clip from the sidecar; returns (filename, content_type, bytes)."""
        safe_id = urllib.parse.quote(drive_file_id, safe="")
        url = f"{self.base_url}/api/files/{safe_id}/stream"
        try:
            resp = httpx.get(url, headers=self._headers(), timeout=STREAM_TIMEOUT_S)
        except httpx.RequestError as exc:
            raise FootageIndexerError(f"Clip download failed: {exc}") from exc
        if resp.status_code != 200:
            raise FootageIndexerError(f"Clip download failed ({resp.status_code}).")
        filename = resp.headers.get("X-Drive-Filename") or f"{drive_file_id}.mp4"
        content_type = resp.headers.get("Content-Type") or "video/mp4"
        return filename, content_type, resp.content


def get_footage_indexer_client(organization: Any) -> FootageIndexerClient | None:
    """Resolve the configured FootageIndexerClient for ``organization``, or None if unconfigured."""
    creds = resolve_integration_credentials(organization, "footage_indexer")
    if not creds:
        return None
    base_url = str(creds.get("base_url") or "").strip()
    if not base_url:
        return None
    return FootageIndexerClient(base_url=base_url, api_token=str(creds.get("api_token") or ""))


def import_drive_clip_to_workspace(
    *,
    organization: Any,
    workspace: Any,
    user: Any,
    drive_file_id: str,
    folder: Any = None,
    title: str = "",
    tags: list[str] | None = None,
):
    """Fetch a matched Google Drive clip via the sidecar and ingest it into Media Library."""
    from apps.media_library.services import create_asset
    from apps.media_library.tasks import process_media_asset

    client = get_footage_indexer_client(organization)
    if client is None:
        raise FootageIndexerError("Drive Footage Visual Indexer integration is not configured.")

    filename, content_type, raw_bytes = client.download_clip_bytes(drive_file_id)
    uploaded = SimpleUploadedFile(filename, raw_bytes, content_type=content_type)
    asset = create_asset(
        organization=organization,
        workspace=workspace,
        uploaded_file=uploaded,
        uploaded_by=user,
        folder=folder,
        title=title or filename,
        tags=tags or ["google-drive"],
    )
    process_media_asset(str(asset.id))
    asset.refresh_from_db()
    return asset
