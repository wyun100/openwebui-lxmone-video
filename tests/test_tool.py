import asyncio
import importlib.util
import pathlib
import re
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOL_PATH = REPO_ROOT / "openwebui_lxmone_video_tool.py"


def _ensure_pydantic_stub() -> None:
    """Inject a minimal pydantic stub ONLY if pydantic is unavailable in the test environment."""
    try:
        import pydantic  # noqa: F401
    except ImportError:
        stub = types.ModuleType("pydantic")

        class _FieldInfo:
            def __init__(self, default=None, **_kwargs):
                self.default = default

        def _Field(default=None, **kwargs):
            return _FieldInfo(default=default, **kwargs)

        class _BaseModel:
            def __init__(self, **kwargs):
                for name, val in type(self).__dict__.items():
                    if name.startswith("_") or callable(val):
                        continue
                    default = val.default if isinstance(val, _FieldInfo) else val
                    setattr(self, name, kwargs.get(name, default))

        stub.BaseModel = _BaseModel
        stub.Field = _Field
        sys.modules["pydantic"] = stub


def _load_tool_module():
    _ensure_pydantic_stub()
    spec = importlib.util.spec_from_file_location("openwebui_lxmone_video_tool", TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


TOOL_MOD = _load_tool_module()


class FakeResponse:
    def __init__(self, status_code: int, payload=None, headers=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text or (str(payload) if payload is not None else "")

    def json(self):
        return self._payload


class TestOpenWebUILxmoneVideoTool(unittest.TestCase):
    def test_metadata_docstring_exact_spec(self):
        doc = TOOL_MOD.__doc__ or ""
        expected_lines = [
            "title: lxmone.xyz AI Video & Image Generator (Seedance 2.6, Wan 3.0, MiniMax H3, Seedream 5.5)",
            "author: wyun100",
            "author_url: https://github.com/wyun100",
            "git_url: https://github.com/wyun100/openwebui-lxmone-video",
            "required_open_webui_version: 0.5.0",
            "requirements: requests",
            "version: 1.0.0",
            "license: MIT",
        ]
        for line in expected_lines:
            self.assertIn(line, doc)
        self.assertEqual(TOOL_MOD.API_ORIGIN, "https://lxmone.xyz")
        # Verify real pydantic import is kept in the tool source.
        source_text = TOOL_PATH.read_text(encoding="utf-8")
        self.assertIn("from pydantic import BaseModel, Field", source_text)

    def test_valves_defaults_and_ssrf_pinning(self):
        tool = TOOL_MOD.Tools()
        self.assertEqual(tool.valves.LXMONE_API_KEY, "")
        self.assertEqual(tool.valves.DEFAULT_VIDEO_MODEL, "seedance-2.6")
        self.assertEqual(tool.valves.DEFAULT_IMAGE_MODEL, "seedream-5.5")
        self.assertEqual(tool.valves.POLL_INTERVAL_SECONDS, 8)
        self.assertEqual(tool.valves.MAX_WAIT_SECONDS, 420)
        self.assertEqual(tool.valves.TIMEOUT_SECONDS, 60)
        self.assertFalse(hasattr(tool.valves, "BASE_URL"))

    def test_live_zero_auth_catalog_and_cjk_filtering(self):
        tool = TOOL_MOD.Tools()
        events = []

        async def emitter(ev):
            events.append(ev)

        # 1. Verify CJK / non-ASCII model ID filtering with mocked payload.
        non_ascii_id = "seedance-2.6-" + "\u5b98"
        mock_payload = {
            "code": 0,
            "data": {
                "models": [
                    {
                        "name": "seedance-2.6",
                        "purpose": "video",
                        "family": "seedance",
                        "available": True,
                        "description_en": "Seedance 2.6 4K per-second video",
                        "pricing_usd": {
                            "summary": "from $0.0552/sec",
                            "video_tiers_usd": [
                                {"resolution": "720p", "price_usd": 0.0552},
                                {"resolution": "4K", "price_usd": 0.1214},
                            ],
                        },
                    },
                    {
                        "name": non_ascii_id,
                        "purpose": "video",
                        "family": "seedance",
                        "available": True,
                        "description_en": "Should be filtered out",
                        "pricing_usd": {"summary": "from $0.0993/sec"},
                    },
                ]
            },
        }
        with patch.object(TOOL_MOD.requests, "get", return_value=FakeResponse(200, mock_payload)):
            md = asyncio.run(
                tool.list_live_models_and_pricing(
                    purpose="video", family="seedance", __event_emitter__=emitter
                )
            )
        self.assertIn("`seedance-2.6`", md)
        self.assertIn("4K: $0.1214/s", md)
        self.assertNotIn(non_ascii_id, md)
        self.assertTrue(events[-1]["data"]["done"])

        # 2. Verify live zero-auth fetch against https://lxmone.xyz/api/v1/docs/model-catalog?lang=en.
        live_events = []

        async def live_emitter(ev):
            live_events.append(ev)

        live_md = asyncio.run(
            tool.list_live_models_and_pricing(
                purpose="video", family="seedance", __event_emitter__=live_emitter
            )
        )
        self.assertIn("`seedance-2.6`", live_md)
        self.assertTrue(all(ord(ch) < 128 or ch in ("\u2014", "\u2013", "\u00b7") for ch in live_md))
        self.assertTrue(live_events[-1]["data"]["done"])

    def test_video_payload_builder_seedance_26_and_guards(self):
        # Seedance 2.6 4K uses `seconds` key and enables native audio.
        payload = TOOL_MOD._build_video_payload(
            prompt="Cinematic tracking shot of a neon rain street",
            model="seedance-2.6",
            duration=10,
            aspect_ratio="16:9",
            resolution="4K",
        )
        self.assertEqual(payload["model"], "seedance-2.6")
        self.assertEqual(payload["seconds"], 10)
        self.assertNotIn("duration", payload)
        self.assertEqual(payload["resolution"], "4K")
        self.assertTrue(payload["generate_audio"])

        # All 5 seedance-2.6* lines route with `seconds`.
        for m, res in (
            ("seedance-2.6", "4K"),
            ("seedance-2.6-flash", "720p"),
            ("seedance-2.6-flash-t", "720p"),
            ("seedance-2.6-g", "1080p"),
            ("seedance-2.6-t", "720p"),
        ):
            p = TOOL_MOD._build_video_payload(prompt="Test clip", model=m, duration=5, resolution=res)
            self.assertIn("seconds", p)

        # seedance-2.6-flash-t rejects base64/data URI, HTTP URLs, localhost, and reference videos.
        with self.assertRaises(ValueError):
            TOOL_MOD._build_video_payload(
                prompt="Test",
                model="seedance-2.6-flash-t",
                duration=5,
                resolution="720p",
                reference_images="data:image/png;base64,AAAA",
            )
        with self.assertRaises(ValueError):
            TOOL_MOD._build_video_payload(
                prompt="Test",
                model="seedance-2.6-flash-t",
                duration=5,
                resolution="720p",
                reference_images="http://example.com/frame.png",
            )
        with self.assertRaises(ValueError):
            TOOL_MOD._build_video_payload(
                prompt="Test",
                model="seedance-2.6-flash-t",
                duration=5,
                resolution="720p",
                reference_images="https://127.0.0.1/internal.png",
            )
        with self.assertRaises(ValueError):
            TOOL_MOD._build_video_payload(
                prompt="Test",
                model="seedance-2.6-flash-t",
                duration=5,
                resolution="720p",
                reference_videos="https://cdn.example.com/ref.mp4",
            )
        with self.assertRaises(ValueError):
            TOOL_MOD._build_video_payload(
                prompt="Test",
                model="seedance-2.6-flash-t",
                duration=5,
                resolution="720p",
                reference_images="https://cdn.example.com/clip.mp4",
            )

        # kling-4.5-preview enforces 10-45s, 480p/1080p, HTTPS-only, and max 2 frames.
        kling_ok = TOOL_MOD._build_video_payload(
            prompt="Mountain flyover",
            model="kling-4.5-preview",
            duration=15,
            resolution="1080p",
            reference_images="https://cdn.example.com/first.png, https://cdn.example.com/last.png",
        )
        self.assertEqual(kling_ok["duration"], 15)
        self.assertEqual(len(kling_ok["reference_images"]), 2)

        with self.assertRaises(ValueError):
            TOOL_MOD._build_video_payload(prompt="Too short", model="kling-4.5-preview", duration=5, resolution="1080p")
        with self.assertRaises(ValueError):
            TOOL_MOD._build_video_payload(prompt="Bad res", model="kling-4.5-preview", duration=10, resolution="720p")
        with self.assertRaises(ValueError):
            TOOL_MOD._build_video_payload(
                prompt="Too many frames",
                model="kling-4.5-preview",
                duration=10,
                resolution="480p",
                reference_images="https://a.example.com/1.png,https://a.example.com/2.png,https://a.example.com/3.png",
            )

        # minimax-h3-30s enforces fixed 30s with `seconds` key.
        mm30 = TOOL_MOD._build_video_payload(
            prompt="Two-part story", model="minimax-h3-30s", duration=30, resolution="720p"
        )
        self.assertEqual(mm30["seconds"], 30)
        with self.assertRaises(ValueError):
            TOOL_MOD._build_video_payload(
                prompt="Wrong dur", model="minimax-h3-30s", duration=15, resolution="720p"
            )

        # wan3.0-video, wan3.0-fixed, pixverse-v7, happywan.
        self.assertEqual(
            TOOL_MOD._build_video_payload(prompt="Wan", model="wan3.0-video", duration=10)["duration"], 10
        )
        self.assertEqual(
            TOOL_MOD._build_video_payload(prompt="Wan fixed", model="wan3.0-fixed", duration=15)["duration"], 15
        )
        self.assertEqual(
            TOOL_MOD._build_video_payload(prompt="PixVerse", model="pixverse-v7", duration=20, resolution="2K")["duration"],
            20,
        )
        self.assertEqual(
            TOOL_MOD._build_video_payload(prompt="HappyWan", model="happywan", duration=12)["seconds"], 12
        )

    def test_generate_video_429_backoff_and_completed(self):
        tool = TOOL_MOD.Tools()
        tool.valves.LXMONE_API_KEY = "sk-test-token"
        events = []

        async def emitter(ev):
            events.append(ev)

        post_mock = MagicMock(return_value=FakeResponse(200, {"id": "vid_12345", "status": "queued"}))
        get_mock = MagicMock(
            side_effect=[
                FakeResponse(429, {"error": "rate_limited"}, headers={"Retry-After": "5"}),
                FakeResponse(409, {"error": "busy"}),
                FakeResponse(
                    200,
                    {
                        "id": "vid_12345",
                        "status": "completed",
                        "metadata": {"direct_url": "https://cdn.lxmone.xyz/out/vid_12345.mp4"},
                    },
                ),
            ]
        )

        with patch.object(TOOL_MOD.requests, "post", post_mock), patch.object(
            TOOL_MOD.requests, "get", get_mock
        ), patch.object(TOOL_MOD.asyncio, "sleep", new=AsyncMock()) as sleep_mock:
            out = asyncio.run(
                tool.generate_video(
                    prompt="Golden hour surf wave",
                    model="seedance-2.6",
                    duration=5,
                    resolution="4K",
                    __event_emitter__=emitter,
                )
            )

        # Single-attempt POST guaranteed (called strictly once).
        self.assertEqual(post_mock.call_count, 1)
        self.assertEqual(get_mock.call_count, 3)
        self.assertEqual(sleep_mock.await_count, 2)
        self.assertIn("https://cdn.lxmone.xyz/out/vid_12345.mp4", out)
        self.assertIn("vid_12345", out)
        self.assertTrue(any(not e["data"]["done"] for e in events))
        self.assertTrue(events[-1]["data"]["done"])

    def test_generate_video_unverified_non_resubmit_halt(self):
        tool = TOOL_MOD.Tools()
        tool.valves.LXMONE_API_KEY = "sk-test-token"
        events = []

        async def emitter(ev):
            events.append(ev)

        post_mock = MagicMock(return_value=FakeResponse(200, {"task_id": "vid_unv_99", "status": "queued"}))
        get_mock = MagicMock(return_value=FakeResponse(200, {"task_id": "vid_unv_99", "status": "unverified"}))

        with patch.object(TOOL_MOD.requests, "post", post_mock), patch.object(
            TOOL_MOD.requests, "get", get_mock
        ):
            out = asyncio.run(
                tool.generate_video(
                    prompt="Storm clouds over fjord",
                    model="wan3.0-fixed",
                    duration=10,
                    __event_emitter__=emitter,
                )
            )

        self.assertEqual(post_mock.call_count, 1)
        self.assertIn("unverified", out.lower())
        self.assertIn("vid_unv_99", out)
        self.assertIn("check_video_task", out)
        self.assertTrue(events[-1]["data"]["done"])

    def test_check_video_task_validation_and_lookup(self):
        tool = TOOL_MOD.Tools()
        tool.valves.LXMONE_API_KEY = "sk-test-token"
        events = []

        async def emitter(ev):
            events.append(ev)

        # Reject path traversal / invalid task_id.
        bad_out = asyncio.run(tool.check_video_task("../etc/passwd", __event_emitter__=emitter))
        self.assertIn("Invalid task_id", bad_out)
        self.assertTrue(events[-1]["data"]["done"])

        # Valid lookup returns completed video link.
        events.clear()
        get_mock = MagicMock(
            return_value=FakeResponse(
                200,
                {
                    "id": "task_ok-01:v2",
                    "status": "completed",
                    "video_url": "https://cdn.lxmone.xyz/v/task_ok.mp4",
                },
            )
        )
        with patch.object(TOOL_MOD.requests, "get", get_mock):
            ok_out = asyncio.run(tool.check_video_task("task_ok-01:v2", __event_emitter__=emitter))

        self.assertIn("https://cdn.lxmone.xyz/v/task_ok.mp4", ok_out)
        self.assertTrue(events[-1]["data"]["done"])

    def test_generate_image_markdown_output(self):
        tool = TOOL_MOD.Tools()
        tool.valves.LXMONE_API_KEY = "sk-test-token"
        events = []

        async def emitter(ev):
            events.append(ev)

        post_mock = MagicMock(
            return_value=FakeResponse(
                200,
                {"data": [{"url": "https://cdn.lxmone.xyz/img/seedream_01.png"}]},
            )
        )
        with patch.object(TOOL_MOD.requests, "post", post_mock):
            out = asyncio.run(
                tool.generate_image(
                    prompt="Studio macro of a sapphire watch",
                    model="seedream-5.5",
                    size="1024x1024",
                    __event_emitter__=emitter,
                )
            )

        self.assertEqual(post_mock.call_count, 1)
        self.assertIn("![Generated by seedream-5.5](https://cdn.lxmone.xyz/img/seedream_01.png)", out)
        self.assertTrue(events[-1]["data"]["done"])

        # Missing API key still emits done=True cleanly.
        no_key_tool = TOOL_MOD.Tools()
        err_events = []

        async def err_emitter(ev):
            err_events.append(ev)

        err_out = asyncio.run(
            no_key_tool.generate_image(
                prompt="Minimal ceramic cup",
                model="gpt-image-2.6",
                __event_emitter__=err_emitter,
            )
        )
        self.assertIn("Missing LXMONE_API_KEY", err_out)
        self.assertTrue(err_events[-1]["data"]["done"])

    def test_generate_video_timeout_and_async_submit_only(self):
        tool = TOOL_MOD.Tools()
        tool.valves.LXMONE_API_KEY = "sk-test-token"
        tool.valves.MAX_WAIT_SECONDS = 30
        events = []

        async def emitter(ev):
            events.append(ev)

        # wait_for_completion=False returns task_id immediately with 0 polls.
        post_mock = MagicMock(return_value=FakeResponse(200, {"id": "vid_async_01", "status": "queued"}))
        get_mock = MagicMock()
        with patch.object(TOOL_MOD.requests, "post", post_mock), patch.object(
            TOOL_MOD.requests, "get", get_mock
        ):
            out = asyncio.run(
                tool.generate_video(
                    prompt="Aerial canyon sunrise",
                    model="seedance-2.6-flash",
                    duration=6,
                    resolution="720p",
                    wait_for_completion=False,
                    __event_emitter__=emitter,
                )
            )
        self.assertEqual(post_mock.call_count, 1)
        self.assertEqual(get_mock.call_count, 0)
        self.assertIn("vid_async_01", out)
        self.assertTrue(events[-1]["data"]["done"])

        # Polling timeout halts cleanly without resubmitting.
        events.clear()
        post_mock_2 = MagicMock(return_value=FakeResponse(200, {"id": "vid_slow_02", "status": "queued"}))
        get_mock_2 = MagicMock(return_value=FakeResponse(200, {"id": "vid_slow_02", "status": "processing"}))
        clock = iter([100.0, 100.0, 105.0, 200.0])
        with patch.object(TOOL_MOD.requests, "post", post_mock_2), patch.object(
            TOOL_MOD.requests, "get", get_mock_2
        ), patch.object(TOOL_MOD, "_monotonic", side_effect=lambda: next(clock, 200.0)), patch.object(
            TOOL_MOD.asyncio, "sleep", new=AsyncMock()
        ):
            out2 = asyncio.run(
                tool.generate_video(
                    prompt="Slow cinematic render",
                    model="seedance-2.6-g",
                    duration=8,
                    resolution="1080p",
                    __event_emitter__=emitter,
                )
            )
        self.assertEqual(post_mock_2.call_count, 1)
        self.assertIn("vid_slow_02", out2)
        self.assertIn("timeout", out2.lower())
        self.assertIn("check_video_task", out2)
        self.assertTrue(events[-1]["data"]["done"])

    def test_strategy_pivot_v2_hygiene_scan(self):
        """Scan all repo files for forbidden brand casing, payment claims, or non-English leaks."""
        files_to_scan = [
            REPO_ROOT / "openwebui_lxmone_video_tool.py",
            REPO_ROOT / "README.md",
            REPO_ROOT / "LICENSE",
            REPO_ROOT / "tests" / "test_tool.py",
        ]
        # Construct sensitive patterns dynamically so test code stays clean.
        forbidden_case_sensitive = [
            "LXM" + "One",
            "LXM" + "one",
            "wy" + "yl.pro",
            "\u00a5",
            "\uffe5",
        ]
        forbidden_regexes = [
            re.compile(r"[\u4e00-\u9fff]"),
            re.compile(r"\b(" + "cn" + "y|rm" + "b|ali" + "pay|we" + "chat\\s*pay|vi" + "sa|master" + "card|apple\\s*pay" + r")\b", re.IGNORECASE),
            re.compile(r"\b(" + "cla" + "ude\\s*3\\.0|happywan-" + "fixed" + r")\b", re.IGNORECASE),
            re.compile(r"\b" + "q" + "q" + r"\b", re.IGNORECASE),
        ]

        for path in files_to_scan:
            content = path.read_text(encoding="utf-8")
            for literal in forbidden_case_sensitive:
                self.assertNotIn(literal, content, f"Forbidden token found in {path.name}")
            for pattern in forbidden_regexes:
                match = pattern.search(content)
                self.assertIsNone(match, f"Hygiene violation in {path.name}: {match.group(0) if match else ''}")


if __name__ == "__main__":
    unittest.main()
