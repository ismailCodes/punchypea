"""Comprehensive tests for PunchyPea Phase 2 (WF02B, WF04, WF05, Navigation Rethink, Workflows Hub)."""

from __future__ import annotations

import array
import contextlib
import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User
from apps.automations.audio_radar import (
    discover_trending_audio_for_workspace,
    is_generic_original_sound,
    run_due_weekly_trending_audio,
)
from apps.automations.models import AutomationRun, TrendingAudioTrack
from apps.automations.settings import get_workflow_settings
from apps.automations.video_analysis import (
    VideoAnalysisError,
    call_byok_vision_llm,
    download_public_reference_video,
    estimate_bpm,
    extract_contact_sheet,
    onset_envelope,
    sample_frame_times,
)
from apps.boards.models import Board, BoardItem, ShotInspiration
from apps.composer.models import Idea, IdeaGroup
from apps.credentials.models import ExternalIntegration
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.settings_manager.models import WorkspaceSetting
from apps.workspaces.models import Workspace


def _mock_http_response(status_code=200, json_data=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = MagicMock(return_value=json_data or {})
    return resp


def _generate_test_mp4(path: Path, *, duration_s: float = 3.0) -> bytes:
    """Create a real tiny MP4 with video frames and a 440Hz audio stream via ffmpeg."""
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=duration={duration_s}:size=320x240:rate=15",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration_s}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return path.read_bytes()


def _make_click_track_pcm(*, bpm: float = 120.0, rate: int = 11025, seconds: float = 8.0) -> bytes:
    """Synthesize a clean periodic pulse train in s16le PCM to verify BPM estimation."""
    total_samples = int(rate * seconds)
    beat_interval = int(rate * 60.0 / bpm)
    samples = array.array("h", [0] * total_samples)
    for beat_start in range(0, total_samples, beat_interval):
        for offset in range(min(300, total_samples - beat_start)):
            env = math.exp(-offset / 80.0)
            samples[beat_start + offset] = int(18000 * env * math.sin(2 * math.pi * 660 * offset / rate))
    return samples.tobytes()


@contextlib.contextmanager
def _media_binaries_or_stub():
    """Use real ffmpeg/ffprobe when available; otherwise provide deterministic Pillow/PCM stubs for minimal CI."""
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        yield True
        return

    from apps.automations.video_analysis import extract_contact_sheet

    def _fake_probe(_path):
        return {
            "duration_s": 8.0,
            "width": 320,
            "height": 240,
            "codec": "h264",
            "has_audio": True,
            "audio_rms_dbfs": -14.5,
            "audio_peak_dbfs": -2.1,
        }

    def _fake_cuts(_path):
        return [1.1, 2.6, 4.2, 5.8, 7.1]

    def _fake_pcm(_path, *, rate=11025, max_seconds=90):
        return _make_click_track_pcm(bpm=120.0, rate=rate, seconds=min(8.0, float(max_seconds)))

    def _fake_sheet(video_path, times, out_dir, tile_width=720):
        def _fake_subprocess(cmd, *args, **kwargs):
            out_file = Path(cmd[-1])
            out_file.parent.mkdir(parents=True, exist_ok=True)
            height = max(180, round(tile_width * 9 / 16))
            Image.new("RGB", (tile_width, height), color=(28, 32, 36)).save(out_file, format="PNG")
            return MagicMock(returncode=0, stdout="", stderr="")

        with (
            patch("apps.automations.video_analysis._require_binary", side_effect=lambda name: name),
            patch("apps.automations.video_analysis.subprocess.run", side_effect=_fake_subprocess),
        ):
            return extract_contact_sheet(video_path, times, out_dir, tile_width=tile_width)

    with (
        patch("apps.automations.video_workflows.probe_video", side_effect=_fake_probe),
        patch("apps.automations.video_workflows.detect_scene_cuts", side_effect=_fake_cuts),
        patch("apps.automations.video_workflows.decode_mono_pcm", side_effect=_fake_pcm),
        patch("apps.automations.video_workflows.extract_contact_sheet", side_effect=_fake_sheet),
    ):
        yield False


class Phase2BaseTestCase(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Creator Studio Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Main Studio")
        self.owner = User.objects.create_user(email="owner@phase2.test", password="pw", tos_accepted_at=timezone.now())
        self.editor = User.objects.create_user(
            email="editor@phase2.test", password="pw", tos_accepted_at=timezone.now()
        )
        OrgMembership.objects.create(user=self.owner, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        OrgMembership.objects.create(user=self.editor, organization=self.org, org_role=OrgMembership.OrgRole.MEMBER)
        WorkspaceMembership.objects.create(
            user=self.owner, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        WorkspaceMembership.objects.create(
            user=self.editor, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.EDITOR
        )


class NavigationAndWorkflowsHubTests(Phase2BaseTestCase):
    def test_grouped_sidebar_nav_renders_on_zero_channel_workspace(self):
        self.client.force_login(self.owner)
        hub_url = reverse("automations:hub", kwargs={"workspace_id": self.ws.id})
        resp = self.client.get(hub_url)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")

        for section in ("PLAN", "PUBLISH", "GROW"):
            self.assertIn(f">{section}</div>", html)

        for label in ("Ideas", "Canvas", "Audio Radar", "Publish", "Social Inbox", "Notifications", "Workflows"):
            self.assertIn(label, html)

        self.assertIn(reverse("automations:hub", kwargs={"workspace_id": self.ws.id}), html)
        self.assertIn(reverse("automations:trending_audio", kwargs={"workspace_id": self.ws.id}), html)

    @override_settings(
        YOUTUBE_DATA_API_KEY="",
        BYOK_LLM_API_KEY="",
        TIKTOK_RESEARCH_API_KEY="",
        GSC_CREDENTIALS_JSON="",
    )
    def test_workflows_hub_cards_status_pills_and_recent_runs(self):
        AutomationRun.objects.create(
            workspace=self.ws,
            workflow_key="style_pacing_analyzer",
            target_id="board-1",
            status=AutomationRun.Status.SUCCEEDED,
        )
        self.client.force_login(self.owner)
        url = reverse("automations:hub", kwargs={"workspace_id": self.ws.id})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")

        for wf in ("WF02A", "WF02B", "WF03", "WF04", "WF05", "WF06"):
            self.assertIn(wf, html)
        self.assertIn("Free Baseline", html)
        self.assertIn("Needs API Key", html)
        self.assertIn("style_pacing_analyzer", html)
        self.assertIn(reverse("automations:workspace_settings", kwargs={"workspace_id": self.ws.id}), html)

        # Configure LLM -> WF02B becomes Ready
        ExternalIntegration.objects.create(
            organization=self.org,
            provider="llm",
            credentials={"provider": "openai", "api_key": "sk-test-123"},
        )
        resp2 = self.client.get(url)
        self.assertContains(resp2, "Ready")


class TrendingAudioRadarWF05Tests(Phase2BaseTestCase):
    def test_eight_language_original_sound_filter(self):
        samples = [
            ("original sound - creator", {}, ""),
            ("Original Audio - studio", {}, ""),
            ("son original - utilisateur", {}, ""),
            ("som original - perfil", {}, ""),
            ("Originalton - konto", {}, ""),
            ("sonido original - cuenta", {}, ""),
            ("suono originale - autore", {}, ""),
            ("origineel geluid - gebruiker", {}, ""),
            ("Custom Track", {"is_original_sound": True, "author": "CreatorA"}, "CreatorA"),
        ]
        for title, info, author in samples:
            self.assertTrue(
                is_generic_original_sound(title, info, author),
                f"Expected generic filter match for {title!r}",
            )

        self.assertFalse(
            is_generic_original_sound(
                "Golden Hour Beats",
                {"is_original_sound": False, "author": "ArtistX"},
                "CreatorA",
            )
        )

    @override_settings(TIKTOK_RESEARCH_API_KEY="")
    def test_scan_endpoint_gated_412_and_status_toggle_and_dedupe(self):
        self.client.force_login(self.owner)
        audio_url = reverse("automations:trending_audio", kwargs={"workspace_id": self.ws.id})
        scan_url = reverse("automations:trending_audio_scan", kwargs={"workspace_id": self.ws.id})

        # Unconfigured -> disabled CTA on page + HTTP 412 on POST
        page_resp = self.client.get(audio_url)
        self.assertEqual(page_resp.status_code, 200)
        self.assertContains(page_resp, "Configure TikTok Short-Form Research in Settings")
        self.assertEqual(self.client.post(scan_url).status_code, 412)

        ExternalIntegration.objects.create(
            organization=self.org,
            provider="tiktok_research",
            credentials={"provider": "tikhub", "api_key": "tt-secret"},
        )

        mock_payload = {
            "data": {
                "search_item_list": [
                    {
                        "aweme_info": {
                            "author": {"nickname": "CreatorOne"},
                            "music": {"title": "son original - CreatorOne", "author": "CreatorOne"},
                            "statistics": {"digg_count": 9000},
                        }
                    },
                    {
                        "aweme_info": {
                            "author": {"nickname": "CreatorTwo"},
                            "music": {"title": "Sunset Drive", "author": "SynthLab"},
                            "statistics": {"digg_count": 4500},
                        }
                    },
                    {
                        "aweme_info": {
                            "author": {"nickname": "CreatorThree"},
                            "music": {"title": "  Sunset   Drive ", "author": "synthlab"},
                            "statistics": {"digg_count": 3200},
                        }
                    },
                ]
            }
        }
        with patch("apps.automations.adapters.httpx.get") as mock_get:
            mock_get.return_value = _mock_http_response(200, mock_payload)
            scan_resp = self.client.post(scan_url, {"niche_queries": "creator vlog"})
            self.assertEqual(scan_resp.status_code, 200)

        tracks = list(TrendingAudioTrack.objects.for_workspace(self.ws.id))
        self.assertEqual(len(tracks), 1)
        track = tracks[0]
        self.assertEqual(track.artist.lower(), "synthlab")
        self.assertGreaterEqual(track.hit_count, 2)
        self.assertEqual(track.status, TrendingAudioTrack.Status.TRENDING)

        # Toggle status via HTMX
        status_url = reverse(
            "automations:trending_audio_status",
            kwargs={"workspace_id": self.ws.id, "track_id": track.id},
        )
        toggle_resp = self.client.post(
            status_url,
            {"status": "cleared"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(toggle_resp.status_code, 200)
        track.refresh_from_db()
        self.assertEqual(track.status, TrendingAudioTrack.Status.CLEARED)

        # Subsequent scan preserves user's cleared status
        with patch("apps.automations.adapters.httpx.get") as mock_get:
            mock_get.return_value = _mock_http_response(200, mock_payload)
            discover_trending_audio_for_workspace(self.ws, niche_queries=["creator vlog"])
        track.refresh_from_db()
        self.assertEqual(track.status, TrendingAudioTrack.Status.CLEARED)

        # Filter tabs work cleanly
        filtered = self.client.get(f"{audio_url}?status=cleared")
        self.assertEqual(filtered.status_code, 200)
        self.assertContains(filtered, "Sunset Drive")
        empty_saved = self.client.get(f"{audio_url}?status=saved")
        self.assertNotContains(empty_saved, "Sunset Drive")

    @override_settings(TIKTOK_RESEARCH_API_KEY="")
    def test_scheduled_weekly_trending_audio_runs_for_due_workspace(self):
        ExternalIntegration.objects.create(
            organization=self.org,
            provider="tiktok_research",
            credentials={"provider": "tikhub", "api_key": "tt-sched"},
        )
        self.client.force_login(self.owner)
        settings_url = reverse("automations:workspace_settings", kwargs={"workspace_id": self.ws.id})
        self.client.post(
            settings_url,
            {
                "trending_audio_enabled": "1",
                "trending_audio_regions": "US, DE",
                "trending_audio_niche_queries": "desk setup",
            },
        )
        prefs = get_workflow_settings(self.ws)
        self.assertTrue(prefs["trending_audio_enabled"])
        self.assertEqual(prefs["trending_audio_regions"], ["US", "DE"])

        with patch("apps.automations.adapters.httpx.get") as mock_get:
            mock_get.return_value = _mock_http_response(
                200,
                {
                    "data": {
                        "search_item_list": [
                            {
                                "aweme_info": {
                                    "author": {"nickname": "C1"},
                                    "music": {"title": "Morning Coffee Loop", "author": "LoFiUnit"},
                                    "statistics": {"digg_count": 1200},
                                }
                            }
                        ]
                    }
                },
            )
            summary = run_due_weekly_trending_audio()
            self.assertEqual(summary["workspaces_checked"], 1)
            self.assertEqual(summary["tracks_saved"], 1)
            # Second immediate call skips due to 6-day cooldown
            summary2 = run_due_weekly_trending_audio()
            self.assertEqual(summary2["workspaces_checked"], 0)
        self.assertTrue(
            WorkspaceSetting.objects.filter(workspace=self.ws, key="workflows.trending_audio.enabled").exists()
        )


class VideoAnalysisEngineAndWF04Tests(Phase2BaseTestCase):
    def test_pure_python_onset_and_bpm_estimator(self):
        pcm = _make_click_track_pcm(bpm=120.0, rate=11025, seconds=8.0)
        env = onset_envelope(pcm, rate=11025, frame=256)
        self.assertTrue(env)
        bpm, strength = estimate_bpm(env, 11025 / 256)
        self.assertAlmostEqual(bpm, 120.0, delta=4.0)
        self.assertGreater(strength, 0.05)

        with self.assertRaises(ValueError):
            estimate_bpm([], 11025 / 256)
        with self.assertRaises(ValueError):
            estimate_bpm([0.0] * 40, 11025 / 256)
        with self.assertRaises(ValueError):
            estimate_bpm([0.5, 0.2, 0.1], 11025 / 256)

    @override_settings(ENABLE_VIDEO_URL_ANALYSIS=False)
    def test_public_video_url_download_disabled_by_default_and_validates_hosts(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(VideoAnalysisError):
            download_public_reference_video("https://www.youtube.com/watch?v=abc", tmp)

        with override_settings(ENABLE_VIDEO_URL_ANALYSIS=True), tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(VideoAnalysisError):
                download_public_reference_video("https://evil.example.com/video.mp4", tmp)
            with self.assertRaises(VideoAnalysisError):
                download_public_reference_video("http://www.youtube.com/watch?v=abc", tmp)

    @override_settings(BYOK_LLM_API_KEY="")
    def test_wf04_zero_key_deterministic_pacing_pins_style_brief_board_item(self):
        board = Board.objects.create(workspace=self.ws, created_by=self.owner, title="Pacing Test Board")
        self.client.force_login(self.owner)

        with _media_binaries_or_stub() as has_ffmpeg:
            if has_ffmpeg:
                with tempfile.TemporaryDirectory() as tmp:
                    video_bytes = _generate_test_mp4(Path(tmp) / "clip.mp4", duration_s=3.0)
            else:
                video_bytes = b"\x00\x00\x00\x18ftypmp42"

            upload = SimpleUploadedFile("clip.mp4", video_bytes, content_type="video/mp4")
            url = reverse("automations:analyze_pacing", kwargs={"workspace_id": self.ws.id})
            resp = self.client.post(url, {"board_id": str(board.id), "file": upload})
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["item"]["kind"], BoardItem.Kind.STYLE_BRIEF)
        self.assertGreater(data["metrics"]["median_shot_s"], 0)
        self.assertGreaterEqual(data["metrics"]["shots_analyzed"], 1)
        self.assertFalse(data["metrics"]["ai_enabled"])

        item = BoardItem.objects.get(id=data["item"]["id"])
        self.assertEqual(item.kind, BoardItem.Kind.STYLE_BRIEF)
        self.assertTrue(
            AutomationRun.objects.filter(
                workspace=self.ws,
                workflow_key="style_pacing_analyzer",
                target_id=str(board.id),
                status=AutomationRun.Status.SUCCEEDED,
            ).exists()
        )

    @override_settings(BYOK_LLM_API_KEY="")
    def test_wf04_with_byok_llm_adds_vision_notes(self):
        ExternalIntegration.objects.create(
            organization=self.org,
            provider="llm",
            credentials={"provider": "openai", "api_key": "sk-vision"},
        )
        board = Board.objects.create(workspace=self.ws, created_by=self.owner, title="AI Pacing Board")
        self.client.force_login(self.owner)

        vision_json = {
            "tiles": [{"label": f"A{i}", "has_text": i % 2 == 0, "framing": "medium shot"} for i in range(1, 9)],
            "transitions": "snappy jump cuts",
            "vibe": "kinetic studio walkthrough",
            "text_position": "top_safe",
            "text_style": "pill",
        }
        url = reverse("automations:analyze_pacing", kwargs={"workspace_id": self.ws.id})
        with _media_binaries_or_stub() as has_ffmpeg:
            if has_ffmpeg:
                with tempfile.TemporaryDirectory() as tmp:
                    video_bytes = _generate_test_mp4(Path(tmp) / "clip-ai.mp4", duration_s=3.0)
            else:
                video_bytes = b"\x00\x00\x00\x18ftypmp42"

            upload = SimpleUploadedFile("clip-ai.mp4", video_bytes, content_type="video/mp4")
            with patch("apps.automations.video_analysis.httpx.post") as mock_post:
                mock_post.return_value = _mock_http_response(
                    200,
                    {"choices": [{"message": {"content": json.dumps(vision_json)}}]},
                )
                resp = self.client.post(url, {"board_id": str(board.id), "file": upload})
        self.assertEqual(resp.status_code, 201)
        payload = resp.json()["metrics"]
        self.assertTrue(payload["ai_enabled"])
        self.assertEqual(payload["vibe"], "kinetic studio walkthrough")
        self.assertEqual(payload["transitions"], "snappy jump cuts")
        self.assertEqual(payload["text_density_pct"], 50.0)


class ShotAngleExtractorWF02BTests(Phase2BaseTestCase):
    def test_sample_frame_times_and_contact_sheet_generation(self):
        # Few cuts falls back to 8 even intervals
        times_few = sample_frame_times([1.2], duration_s=16.0, tiles=8)
        self.assertEqual(len(times_few), 8)

        # Many cuts selects 8 representative shots
        cuts = [2.0 * i for i in range(1, 15)]
        times_many = sample_frame_times(cuts, duration_s=40.0, tiles=8)
        self.assertEqual(len(times_many), 8)
        self.assertEqual(times_many, sorted(times_many))

        with self.assertRaises(ValueError):
            sample_frame_times([], duration_s=0.0)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            mp4_path = tmp_dir / "sample.mp4"
            times_short = sample_frame_times([], duration_s=3.0, tiles=8)
            if shutil.which("ffmpeg") and shutil.which("ffprobe"):
                _generate_test_mp4(mp4_path, duration_s=3.0)
                sheet_path, frames, labels = extract_contact_sheet(
                    mp4_path, times_short, tmp_dir / "out", tile_width=320
                )
            else:
                mp4_path.write_bytes(b"\x00\x00\x00\x18ftypmp42")

                def _fake_ffmpeg(cmd, *args, **kwargs):
                    out_file = Path(cmd[-1])
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    Image.new("RGB", (320, 180), color=(24, 28, 32)).save(out_file, format="PNG")
                    return MagicMock(returncode=0, stdout="", stderr="")

                with (
                    patch("apps.automations.video_analysis._require_binary", side_effect=lambda name: name),
                    patch("apps.automations.video_analysis.subprocess.run", side_effect=_fake_ffmpeg),
                ):
                    sheet_path, frames, labels = extract_contact_sheet(
                        mp4_path, times_short, tmp_dir / "out", tile_width=320
                    )
            self.assertTrue(sheet_path.is_file())
            self.assertEqual(len(frames), 8)
            self.assertEqual(labels, [f"A{i}" for i in range(1, 9)])
            with Image.open(sheet_path) as img:
                self.assertEqual(img.size[0], 4 * 320)

    def test_call_byok_vision_llm_supports_all_four_providers(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "sheet.png"
            Image.new("RGB", (64, 64), color=(10, 20, 30)).save(img_path, format="PNG")
            expected = {"hook_beat": "Quick whip pan", "payoff_shot": "Hero reveal", "angles": []}

            with patch("apps.automations.video_analysis.httpx.post") as mock_post:
                mock_post.return_value = _mock_http_response(
                    200, {"choices": [{"message": {"content": json.dumps(expected)}}]}
                )
                out = call_byok_vision_llm({"provider": "openai", "api_key": "k"}, "prompt", img_path)
                self.assertEqual(out["hook_beat"], "Quick whip pan")

                mock_post.return_value = _mock_http_response(
                    200, {"content": [{"type": "text", "text": json.dumps(expected)}]}
                )
                out_ant = call_byok_vision_llm({"provider": "anthropic", "api_key": "k"}, "prompt", img_path)
                self.assertEqual(out_ant["payoff_shot"], "Hero reveal")

                mock_post.return_value = _mock_http_response(
                    200, {"candidates": [{"content": {"parts": [{"text": json.dumps(expected)}]}}]}
                )
                out_gem = call_byok_vision_llm({"provider": "gemini", "api_key": "k"}, "prompt", img_path)
                self.assertEqual(out_gem["hook_beat"], "Quick whip pan")

    @override_settings(BYOK_LLM_API_KEY="")
    def test_wf02b_gated_412_and_pins_shot_angle_sheet_from_board_and_idea(self):
        board = Board.objects.create(workspace=self.ws, created_by=self.owner, title="Angles Board")
        group = IdeaGroup.objects.create(workspace=self.ws, name="Idea", position=0)
        idea = Idea.objects.create(workspace=self.ws, group=group, title="Studio Lighting Breakdown")
        self.client.force_login(self.owner)

        # Disabled CTA visible on board_detail and idea_page; POST returns 412
        board_resp = self.client.get(
            reverse("boards:board_detail", kwargs={"workspace_id": self.ws.id, "board_id": board.id})
        )
        self.assertContains(board_resp, "Configure BYOK AI Provider in Settings")
        idea_resp = self.client.get(
            reverse("composer:idea_page", kwargs={"workspace_id": self.ws.id, "idea_id": idea.id})
        )
        self.assertContains(idea_resp, "Extract Shot Angles to Canvas")
        self.assertContains(idea_resp, "Configure BYOK AI Provider in Settings")

        extract_url = reverse("automations:extract_shot_angles", kwargs={"workspace_id": self.ws.id})
        self.assertEqual(self.client.post(extract_url, {"board_id": str(board.id)}).status_code, 412)

        ExternalIntegration.objects.create(
            organization=self.org,
            provider="llm",
            credentials={"provider": "openai", "api_key": "sk-angles"},
        )

        angles_payload = {
            "hook_beat": "Rapid dolly-in to subject hands",
            "payoff_shot": "Wide reveal with key light flare",
            "angles": [
                {"framing": "overhead tight", "action": "Tools laid out on desk", "vertical_safe": True, "must": True},
                {
                    "framing": "eye-level medium",
                    "action": "Host introduces concept",
                    "vertical_safe": True,
                    "must": True,
                },
                {"framing": "low-angle push", "action": "Subject enters frame", "vertical_safe": True, "must": False},
                {
                    "framing": "over-shoulder tight",
                    "action": "Screen detail check",
                    "vertical_safe": False,
                    "must": False,
                },
                {"framing": "macro detail", "action": "Dial adjustment closeup", "vertical_safe": True, "must": True},
                {"framing": "wide establishing", "action": "Full room reveal", "vertical_safe": False, "must": False},
            ],
        }

        with _media_binaries_or_stub() as has_ffmpeg:
            if has_ffmpeg:
                with tempfile.TemporaryDirectory() as tmp:
                    video_bytes = _generate_test_mp4(Path(tmp) / "angles.mp4", duration_s=3.0)
            else:
                video_bytes = b"\x00\x00\x00\x18ftypmp42"

            upload = SimpleUploadedFile("angles.mp4", video_bytes, content_type="video/mp4")
            with patch("apps.automations.video_analysis.httpx.post") as mock_post:
                mock_post.return_value = _mock_http_response(
                    200,
                    {"choices": [{"message": {"content": json.dumps(angles_payload)}}]},
                )
                resp = self.client.post(
                    extract_url,
                    {"board_id": str(board.id), "file": upload, "response_format": "json"},
                    HTTP_ACCEPT="application/json",
                )
            self.assertEqual(resp.status_code, 201)
            body = resp.json()
            self.assertTrue(body["ok"])
            self.assertEqual(body["angles_count"], 6)
            self.assertTrue(board.items.filter(kind=BoardItem.Kind.COLUMN, title="Shot-Angle Sheet").exists())
            self.assertEqual(board.items.filter(kind=BoardItem.Kind.SHOT_REF).count(), 6)
            self.assertEqual(
                ShotInspiration.objects.filter(workspace=self.ws, provider="shot_angle_extractor").count(), 6
            )

            # Now run from Idea page (auto-creates linked Board for the Idea)
            upload2 = SimpleUploadedFile("idea-angles.mp4", video_bytes, content_type="video/mp4")
            with patch("apps.automations.video_analysis.httpx.post") as mock_post:
                mock_post.return_value = _mock_http_response(
                    200,
                    {"choices": [{"message": {"content": json.dumps(angles_payload)}}]},
                )
                idea_post = self.client.post(
                    extract_url,
                    {"idea_id": str(idea.id), "file": upload2},
                    HTTP_HX_REQUEST="true",
                )
            self.assertEqual(idea_post.status_code, 200)
            self.assertContains(idea_post, "Open Shot-Angle Sheet on Canvas")
            linked_board = Board.objects.filter(workspace=self.ws, idea=idea).first()
            self.assertIsNotNone(linked_board)
            self.assertTrue(linked_board.items.filter(kind=BoardItem.Kind.COLUMN, title="Shot-Angle Sheet").exists())
