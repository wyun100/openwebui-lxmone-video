"""
title: lxmone.xyz AI Video & Image Generator (Seedance 2.6, Wan 3.0, MiniMax H3, Seedream 5.5)
author: wyun100
author_url: https://github.com/wyun100
git_url: https://github.com/wyun100/openwebui-lxmone-video
description: Generate AI videos (Seedance 2.6 4K, Wan 3.0, MiniMax H3, Kling 4.5, PixVerse V7, HappyWan) and images (Seedream 5.5, GPT-Image-2.6, Nano Banana 3) plus check live zero-auth USD pricing inside Open WebUI via one lxmone.xyz API key.
required_open_webui_version: 0.5.0
requirements: requests
version: 1.0.0
license: MIT
"""

import asyncio
import ipaddress
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import requests
from pydantic import BaseModel, Field

# Strictly pinned API origin (SSRF-safe; never allow arbitrary base URL overrides).
API_ORIGIN = "https://lxmone.xyz"
API_V1_BASE = f"{API_ORIGIN}/v1"
CATALOG_URL = f"{API_ORIGIN}/api/v1/docs/model-catalog?lang=en"

TASK_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
DATA_URI_PATTERN = re.compile(r"^data:[^;]+;base64,.+$", re.IGNORECASE | re.DOTALL)
VIDEO_EXT_PATTERN = re.compile(r"\.(mp4|mov|webm|mkv|avi|m4v)(?:$|[?#])", re.IGNORECASE)

# Video model routing tables verified against lxmone.xyz live API specification.
SECONDS_KEY_MODELS = frozenset(
    {
        "seedance-2.6",
        "seedance-2.6-flash",
        "seedance-2.6-flash-t",
        "seedance-2.6-g",
        "seedance-2.6-t",
        "minimax-h3-8s",
        "minimax-h3-15s",
        "minimax-h3-20s",
        "minimax-h3-30s",
        "happywan",
        "happywan-prime",
        "happywan-prime-fixed",
        "seedance2.5h",
        "seedance2.5v",
        "seedance2.5n",
    }
)

HTTPS_ONLY_REFERENCE_MODELS = frozenset(
    {
        "seedance-2.6-flash-t",
        "kling-4.5-preview",
        "kling-4.0-flash",
        "pixverse-v7",
        "happywan",
        "happywan-prime",
        "happywan-prime-fixed",
        "wan3.0-fixed",
    }
)

NATIVE_AUDIO_VIDEO_MODELS = frozenset(
    {
        "seedance-2.6",
        "seedance-2.6-t",
        "wan3.0-fixed",
        "pixverse-v7",
    }
)

VIDEO_MODEL_RULES: Dict[str, Dict[str, Any]] = {
    "seedance-2.6": {
        "min_sec": 5,
        "max_sec": 30,
        "resolutions": ("720p", "1080p", "4K"),
        "default_res": "720p",
    },
    "seedance-2.6-flash": {
        "min_sec": 4,
        "max_sec": 30,
        "resolutions": ("480p", "720p", "1080p"),
        "default_res": "480p",
    },
    "seedance-2.6-flash-t": {
        "min_sec": 4,
        "max_sec": 30,
        "resolutions": ("480p", "720p"),
        "default_res": "720p",
        "allow_ref_videos": False,
        "max_ref_images": 10,
    },
    "seedance-2.6-g": {
        "min_sec": 4,
        "max_sec": 30,
        "resolutions": ("720p", "1080p", "4K"),
        "default_res": "720p",
    },
    "seedance-2.6-t": {
        "min_sec": 4,
        "max_sec": 30,
        "resolutions": ("720p",),
        "default_res": "720p",
    },
    "wan3.0-video": {
        "min_sec": 4,
        "max_sec": 30,
        "resolutions": ("480p", "720p", "1080p"),
        "default_res": "720p",
    },
    "wan3.0-fixed": {
        "min_sec": 5,
        "max_sec": 30,
        "resolutions": ("720p", "1080p"),
        "default_res": "720p",
    },
    "minimax-h3-8s": {
        "min_sec": 2,
        "max_sec": 8,
        "resolutions": ("480p", "720p", "1080p", "2K"),
        "default_res": "720p",
    },
    "minimax-h3-15s": {
        "min_sec": 2,
        "max_sec": 15,
        "resolutions": ("720p",),
        "default_res": "720p",
    },
    "minimax-h3-30s": {
        "fixed_sec": 30,
        "min_sec": 30,
        "max_sec": 30,
        "resolutions": ("720p",),
        "default_res": "720p",
    },
    "kling-4.5-preview": {
        "min_sec": 10,
        "max_sec": 45,
        "resolutions": ("480p", "1080p"),
        "default_res": "480p",
        "allow_ref_videos": False,
        "max_ref_images": 2,
    },
    "pixverse-v7": {
        "min_sec": 4,
        "max_sec": 60,
        "resolutions": ("480p", "720p", "1080p", "2K"),
        "default_res": "720p",
    },
    "happywan": {
        "min_sec": 4,
        "max_sec": 45,
        "resolutions": ("480p", "720p", "1080p"),
        "default_res": "720p",
    },
}


def _is_pure_ascii_model_id(name: str) -> bool:
    """Return True only for non-empty printable ASCII model IDs (strictly excludes CJK/non-ASCII)."""
    if not isinstance(name, str):
        return False
    stripped = name.strip()
    if not stripped:
        return False
    return all(32 <= ord(ch) <= 126 for ch in stripped)


def _sanitize_english_text(text: Any) -> str:
    """Drop non-ASCII/CJK text or non-USD symbols from catalog descriptions."""
    if not isinstance(text, str):
        return ""
    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        return ""
    if any(ord(ch) > 127 for ch in cleaned):
        return ""
    if re.search(r"\b1\.5x\b|multiplier", cleaned, re.IGNORECASE):
        return ""
    return cleaned


def _parse_reference_list(raw: str) -> List[str]:
    """Parse newline-separated or comma-separated reference URLs while preserving data: URIs."""
    if not isinstance(raw, str) or not raw.strip():
        return []
    out: List[str] = []
    for line in raw.strip().splitlines():
        item = line.strip()
        if not item:
            continue
        if DATA_URI_PATTERN.match(item):
            out.append(item)
        else:
            for part in item.split(","):
                piece = part.strip()
                if piece:
                    out.append(piece)
    return out


def _is_public_https_url(url: str) -> bool:
    """Verify URL is https:// and points to a public hostname (not loopback, private, or link-local)."""
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower().strip("[]")
    if host in ("localhost", "0.0.0.0", "::1", "::") or host.endswith(
        (".local", ".internal", ".localhost")
    ):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    except ValueError:
        if "." not in host:
            return False
    return True


def _normalize_resolution(resolution: str) -> str:
    cleaned = (resolution or "720p").strip()
    upper = cleaned.upper()
    if upper in ("2K", "4K"):
        return upper
    return cleaned.lower()


def _extract_task_id(body: Dict[str, Any]) -> str:
    for key in ("id", "task_id", "request_id"):
        val = body.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    nested = body.get("data")
    if isinstance(nested, dict):
        for key in ("id", "task_id", "request_id"):
            val = nested.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    raise ValueError(f"No task_id returned in lxmone.xyz response: {str(body)[:300]}")


def _extract_video_url(task_data: Dict[str, Any], task_id: str) -> str:
    metadata = task_data.get("metadata")
    if isinstance(metadata, dict):
        direct_url = metadata.get("direct_url")
        if isinstance(direct_url, str) and direct_url.strip():
            return direct_url.strip()
    for key in ("video_url", "url"):
        val = task_data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return f"{API_V1_BASE}/videos/{quote(task_id, safe='')}/content"


def _format_pricing_cell(pricing_usd: Dict[str, Any]) -> str:
    tiers = pricing_usd.get("video_tiers_usd")
    if isinstance(tiers, list) and tiers:
        parts = []
        for tier in tiers:
            if not isinstance(tier, dict):
                continue
            res = str(tier.get("resolution", "")).strip()
            price = tier.get("price_usd")
            if res and isinstance(price, (int, float)) and all(
                32 <= ord(c) <= 126 for c in res
            ):
                parts.append(f"{res}: ${price:.4f}/s")
        if parts:
            return ", ".join(parts)
    summary = _sanitize_english_text(pricing_usd.get("summary", ""))
    if summary:
        return summary
    from_usd = pricing_usd.get("from_usd")
    if isinstance(from_usd, (int, float)):
        return f"from ${from_usd:.4f} USD"
    return "See live pricing"


def _build_video_payload(
    prompt: str,
    model: str,
    duration: int = 5,
    aspect_ratio: str = "16:9",
    resolution: str = "720p",
    reference_images: str = "",
    reference_videos: str = "",
) -> Dict[str, Any]:
    """Validate parameters and build the exact /v1/videos payload for lxmone.xyz."""
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ValueError("Prompt is required for video generation.")

    clean_model = (model or "").strip()
    if not _is_pure_ascii_model_id(clean_model):
        raise ValueError(f"Invalid model ID '{model}'. Provide an ASCII lxmone.xyz model ID.")

    lower = clean_model.lower()
    rule = VIDEO_MODEL_RULES.get(lower, {})
    norm_res = _normalize_resolution(resolution)
    clean_ratio = (aspect_ratio or "16:9").strip()

    try:
        dur_int = int(round(float(duration)))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid duration '{duration}'. Expected integer seconds.") from exc

    # Validate duration bounds per model.
    if "fixed_sec" in rule:
        if dur_int != rule["fixed_sec"]:
            raise ValueError(
                f"Model '{clean_model}' has a fixed duration of {rule['fixed_sec']}s (received {dur_int}s)."
            )
    else:
        min_sec = int(rule.get("min_sec", 1))
        max_sec = int(rule.get("max_sec", 60))
        if dur_int < min_sec or dur_int > max_sec:
            raise ValueError(
                f"Model '{clean_model}' requires duration between {min_sec}s and {max_sec}s (received {dur_int}s)."
            )

    # Validate supported resolutions per model.
    allowed_res = rule.get("resolutions")
    if allowed_res and norm_res not in allowed_res:
        raise ValueError(
            f"Model '{clean_model}' supports resolutions {', '.join(allowed_res)} (received '{resolution}')."
        )

    ref_imgs = _parse_reference_list(reference_images)
    ref_vids = _parse_reference_list(reference_videos)

    # Reject reference videos on models that forbid them (e.g. seedance-2.6-flash-t, kling-4.5-preview).
    if rule.get("allow_ref_videos") is False:
        if ref_vids or any(VIDEO_EXT_PATTERN.search(u) for u in ref_imgs):
            raise ValueError(
                f"Model '{clean_model}' does not support reference videos. Remove reference video URLs or switch to 'seedance-2.6' / 'seedance-2.6-flash'."
            )

    # Enforce public-HTTPS-only reference URLs where upstream rejects base64/data URIs or HTTP.
    if lower in HTTPS_ONLY_REFERENCE_MODELS:
        for item in ref_imgs + ref_vids:
            if DATA_URI_PATTERN.match(item):
                raise ValueError(
                    f"Model '{clean_model}' only accepts public HTTPS URLs (base64/data URIs are not supported)."
                )
            if not _is_public_https_url(item):
                raise ValueError(
                    f"Model '{clean_model}' requires public HTTPS URLs (https://...) for references; received '{item[:80]}'."
                )
    else:
        for item in ref_imgs:
            if not (DATA_URI_PATTERN.match(item) or _is_public_https_url(item)):
                raise ValueError(
                    f"Invalid reference image '{item[:80]}'. Provide a public HTTPS URL or a data:image/...;base64,... URI."
                )
        for item in ref_vids:
            if not _is_public_https_url(item):
                raise ValueError(
                    f"Reference videos must be public HTTPS URLs (https://...); received '{item[:80]}'."
                )

    max_ref_images = rule.get("max_ref_images")
    if isinstance(max_ref_images, int) and len(ref_imgs) > max_ref_images:
        raise ValueError(
            f"Model '{clean_model}' supports at most {max_ref_images} reference image(s) (received {len(ref_imgs)})."
        )

    duration_key = "seconds" if lower in SECONDS_KEY_MODELS else "duration"
    payload: Dict[str, Any] = {
        "model": clean_model,
        "prompt": clean_prompt,
        duration_key: dur_int,
        "aspect_ratio": clean_ratio,
        "resolution": norm_res,
    }

    if ref_imgs:
        payload["reference_images"] = ref_imgs
    if ref_vids:
        payload["reference_videos"] = ref_vids
    if lower in NATIVE_AUDIO_VIDEO_MODELS:
        payload["generate_audio"] = True

    return payload


def _monotonic() -> float:
    return time.monotonic()


class Tools:
    class Valves(BaseModel):
        LXMONE_API_KEY: str = Field(
            default="",
            description="Your lxmone.xyz API key from https://lxmone.xyz (pay-as-you-go via on-chain USDT/USDC starting from $2; not required for list_live_models_and_pricing).",
        )
        DEFAULT_VIDEO_MODEL: str = Field(
            default="seedance-2.6",
            description="Default video model ID when not specified in chat (e.g. seedance-2.6, seedance-2.6-flash, wan3.0-video, wan3.0-fixed, minimax-h3-8s, minimax-h3-30s, kling-4.5-preview, pixverse-v7, happywan).",
        )
        DEFAULT_IMAGE_MODEL: str = Field(
            default="seedream-5.5",
            description="Default image model ID when not specified in chat (e.g. seedream-5.5, gpt-image-2.6, nano-banana-3).",
        )
        POLL_INTERVAL_SECONDS: int = Field(
            default=8,
            ge=3,
            le=60,
            description="Polling interval in seconds while waiting for an async video task to complete.",
        )
        MAX_WAIT_SECONDS: int = Field(
            default=420,
            ge=30,
            le=1800,
            description="Maximum total seconds to poll before halting cleanly and returning task_id without re-submitting.",
        )
        TIMEOUT_SECONDS: int = Field(
            default=60,
            ge=10,
            le=300,
            description="HTTP request timeout in seconds for lxmone.xyz API calls.",
        )

    def __init__(self) -> None:
        self.valves = self.Valves()

    async def _emit_status(
        self,
        __event_emitter__: Optional[Callable[[Dict[str, Any]], Any]],
        description: str,
        done: bool = False,
    ) -> None:
        if not __event_emitter__:
            return
        event = {
            "type": "status",
            "data": {"description": description, "done": done},
        }
        result = __event_emitter__(event)
        if asyncio.iscoroutine(result):
            await result

    def _require_api_key(self) -> str:
        api_key = (self.valves.LXMONE_API_KEY or "").strip()
        if not api_key:
            raise ValueError(
                "Missing LXMONE_API_KEY in tool Valves. Open Workspace -> Tools -> lxmone.xyz -> Valves and set your API key from https://lxmone.xyz/pricing."
            )
        return api_key

    def _auth_headers(self, api_key: str, json_body: bool = False) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _http_get(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[int] = None,
    ) -> requests.Response:
        return requests.get(
            url,
            headers=headers or {"Accept": "application/json"},
            timeout=timeout or self.valves.TIMEOUT_SECONDS,
        )

    def _http_post_once(
        self,
        url: str,
        headers: Dict[str, str],
        payload: Dict[str, Any],
        timeout: Optional[int] = None,
    ) -> requests.Response:
        """Single-attempt POST for billable endpoints. Never auto-retries."""
        return requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=timeout or self.valves.TIMEOUT_SECONDS,
        )

    async def list_live_models_and_pricing(
        self,
        purpose: str = "video",
        family: str = "",
        __event_emitter__: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> str:
        """
        Fetch live available models and transparent USD pricing from lxmone.xyz (zero authentication required).

        :param purpose: Filter by modality: "video", "image", "audio", "language", or "all" (default: "video").
        :param family: Optional case-insensitive filter by model family or name (e.g. "seedance", "wan", "minimax", "kling", "seedream").
        :return: Clean Markdown table of live USD pricing for ASCII model IDs.
        """
        await self._emit_status(
            __event_emitter__,
            "Fetching live zero-auth USD model catalog from lxmone.xyz...",
            done=False,
        )
        try:
            resp = await asyncio.to_thread(
                self._http_get,
                CATALOG_URL,
                {"Accept": "application/json"},
                min(self.valves.TIMEOUT_SECONDS, 30),
            )
            if resp.status_code < 200 or resp.status_code >= 300:
                await self._emit_status(
                    __event_emitter__,
                    f"Catalog request failed (HTTP {resp.status_code}).",
                    done=True,
                )
                return f"Error fetching live catalog from lxmone.xyz (HTTP {resp.status_code}): {resp.text[:300]}"

            body = resp.json()
            data = body.get("data") if isinstance(body, dict) else {}
            raw_models = data.get("models", []) if isinstance(data, dict) else []

            purpose_filter = (purpose or "").strip().lower()
            if purpose_filter == "all":
                purpose_filter = ""
            family_filter = (family or "").strip().lower()

            rows: List[Tuple[str, str, str, str, str]] = []
            for item in raw_models:
                if not isinstance(item, dict):
                    continue
                if item.get("available") is not True:
                    continue
                model_name = item.get("name", "")
                # Strictly exclude any model ID with non-ASCII or CJK characters.
                if not _is_pure_ascii_model_id(model_name):
                    continue

                item_purpose = str(item.get("purpose", "")).strip().lower()
                item_family = str(item.get("family", "")).strip()
                if purpose_filter and item_purpose != purpose_filter:
                    continue
                if family_filter and (
                    family_filter not in item_family.lower()
                    and family_filter not in model_name.lower()
                ):
                    continue

                pricing_usd = item.get("pricing_usd")
                if not isinstance(pricing_usd, dict):
                    continue

                price_str = _format_pricing_cell(pricing_usd)
                desc = _sanitize_english_text(
                    item.get("description_en") or item.get("description") or ""
                )
                if len(desc) > 120:
                    desc = desc[:117].rstrip() + "..."
                rows.append(
                    (
                        model_name.strip(),
                        item_purpose or "other",
                        item_family or "-",
                        price_str,
                        desc or "-",
                    )
                )

            rows.sort(key=lambda r: (r[1], r[0].lower()))
            await self._emit_status(
                __event_emitter__,
                f"Loaded {len(rows)} live lxmone.xyz model(s).",
                done=True,
            )

            if not rows:
                return (
                    f"No live ASCII models matched filters `purpose={purpose or 'all'}`, `family={family or 'any'}`.\n\n"
                    "Browse full live pricing at https://lxmone.xyz/pricing."
                )

            lines = [
                f"### Live lxmone.xyz USD Pricing ({len(rows)} available models)",
                "",
                "| Model ID | Purpose | Family | USD Pricing | Highlights |",
                "| --- | --- | --- | --- | --- |",
            ]
            for name, purp, fam, price, desc in rows:
                safe_desc = desc.replace("|", "/")
                safe_price = price.replace("|", "/")
                lines.append(f"| `{name}` | {purp} | {fam} | {safe_price} | {safe_desc} |")

            lines.extend(
                [
                    "",
                    "- **Live Pricing:** https://lxmone.xyz/pricing",
                    "- **Cost Calculator:** https://lxmone.xyz/tools/ai-video-api-cost-calculator",
                    "- **Billing:** Pay-as-you-go via on-chain USDT / USDC (starting from $2), no monthly fee, credits never expire, failed jobs auto-refunded.",
                ]
            )
            return "\n".join(lines)
        except Exception as exc:
            await self._emit_status(
                __event_emitter__,
                "Failed to fetch live lxmone.xyz catalog.",
                done=True,
            )
            return f"Error fetching live lxmone.xyz pricing: {exc}"

    async def generate_video(
        self,
        prompt: str,
        model: str = "",
        duration: int = 5,
        aspect_ratio: str = "16:9",
        resolution: str = "720p",
        reference_images: str = "",
        wait_for_completion: bool = True,
        reference_videos: str = "",
        __event_emitter__: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> str:
        """
        Generate an AI video via lxmone.xyz with single-attempt billing safety and built-in async polling.

        Supports Seedance 2.6 (`seedance-2.6`, `seedance-2.6-flash`, `seedance-2.6-flash-t`, `seedance-2.6-g`, `seedance-2.6-t`),
        Wan 3.0 (`wan3.0-video`, `wan3.0-fixed`), MiniMax H3 (`minimax-h3-8s`, `minimax-h3-15s`, `minimax-h3-30s`),
        Kling 4.5 (`kling-4.5-preview`), PixVerse V7 (`pixverse-v7`), and HappyWan (`happywan`).

        :param prompt: Visual, motion, and audio/scene description for the video.
        :param model: Model ID (defaults to Valves.DEFAULT_VIDEO_MODEL, usually "seedance-2.6").
        :param duration: Video duration in seconds (model-specific range; e.g. 5-30 for seedance-2.6, 10-45 for kling-4.5-preview, 30 for minimax-h3-30s).
        :param aspect_ratio: Aspect ratio such as "16:9", "9:16", "1:1", "4:3", "3:4", or "21:9".
        :param resolution: Output resolution such as "480p", "720p", "1080p", "2K", or "4K" (model-dependent).
        :param reference_images: Optional comma-separated or newline-separated public HTTPS URLs (or data:image/...;base64,... URIs where supported).
        :param wait_for_completion: If True, poll automatically until completed/failed/unverified/timeout. If False, return task_id immediately.
        :param reference_videos: Optional comma-separated or newline-separated public HTTPS reference video URLs (rejected on seedance-2.6-flash-t and kling-4.5-preview).
        :return: Markdown summary containing the generated video link or safe task_id lookup instructions.
        """
        selected_model = (model or "").strip() or self.valves.DEFAULT_VIDEO_MODEL
        await self._emit_status(
            __event_emitter__,
            f"Validating video request for {selected_model}...",
            done=False,
        )
        try:
            api_key = self._require_api_key()
            payload = _build_video_payload(
                prompt=prompt,
                model=selected_model,
                duration=duration,
                aspect_ratio=aspect_ratio,
                resolution=resolution,
                reference_images=reference_images,
                reference_videos=reference_videos,
            )

            await self._emit_status(
                __event_emitter__,
                f"Submitting single-attempt video job to lxmone.xyz ({selected_model})...",
                done=False,
            )
            # Single-attempt billable POST: ZERO blind retries.
            create_resp = await asyncio.to_thread(
                self._http_post_once,
                f"{API_V1_BASE}/videos",
                self._auth_headers(api_key, json_body=True),
                payload,
                self.valves.TIMEOUT_SECONDS,
            )
            if create_resp.status_code < 200 or create_resp.status_code >= 300:
                await self._emit_status(
                    __event_emitter__,
                    f"Video submission failed (HTTP {create_resp.status_code}).",
                    done=True,
                )
                return (
                    f"lxmone.xyz rejected video submission for `{selected_model}` "
                    f"(HTTP {create_resp.status_code}): {create_resp.text[:400]}\n\n"
                    "No automatic retry was performed to avoid duplicate charges."
                )

            created_body = create_resp.json()
            task_id = _extract_task_id(created_body)
            if not TASK_ID_PATTERN.match(task_id):
                raise ValueError(f"Received unexpected task_id format from API: '{task_id[:64]}'")

            if not wait_for_completion:
                await self._emit_status(
                    __event_emitter__,
                    f"Video job submitted ({task_id}).",
                    done=True,
                )
                return (
                    f"### Video Task Submitted\n\n"
                    f"- **Model:** `{selected_model}`\n"
                    f"- **Task ID:** `{task_id}`\n"
                    f"- **Status:** `{created_body.get('status', 'queued')}`\n\n"
                    f"Call `check_video_task(task_id=\"{task_id}\")` to retrieve the completed video URL without re-billing."
                )

            poll_url = f"{API_V1_BASE}/videos/{quote(task_id, safe='')}"
            poll_interval = max(3, int(self.valves.POLL_INTERVAL_SECONDS))
            max_wait = max(30, int(self.valves.MAX_WAIT_SECONDS))
            deadline = _monotonic() + max_wait
            poll_count = 0

            while True:
                if _monotonic() >= deadline:
                    await self._emit_status(
                        __event_emitter__,
                        f"Polling timed out for {task_id}; halted safely without re-submitting.",
                        done=True,
                    )
                    return (
                        f"### Video Task Still Running (Timed Out Safely)\n\n"
                        f"- **Model:** `{selected_model}`\n"
                        f"- **Task ID:** `{task_id}`\n"
                        f"- **Status:** `timeout` (after {poll_count} polls)\n\n"
                        f"**Do NOT blindly resubmit** (your job may still finish on lxmone.xyz). "
                        f"Run `check_video_task(task_id=\"{task_id}\")` in a moment to check status without re-billing."
                    )

                poll_count += 1
                await self._emit_status(
                    __event_emitter__,
                    f"Polling lxmone.xyz video task {task_id} (attempt {poll_count})...",
                    done=False,
                )
                poll_resp = await asyncio.to_thread(
                    self._http_get,
                    poll_url,
                    self._auth_headers(api_key),
                    min(self.valves.TIMEOUT_SECONDS, 30),
                )

                if poll_resp.status_code == 429:
                    retry_after_raw = poll_resp.headers.get("Retry-After", "")
                    try:
                        retry_after = max(5, int(float(retry_after_raw)))
                    except (TypeError, ValueError):
                        retry_after = max(poll_interval, 15)
                    remaining = max(0.0, deadline - _monotonic())
                    await self._emit_status(
                        __event_emitter__,
                        f"Rate-limited (HTTP 429) while polling {task_id}; backing off {retry_after}s...",
                        done=False,
                    )
                    await asyncio.sleep(min(float(retry_after), remaining))
                    continue

                if poll_resp.status_code == 409:
                    remaining = max(0.0, deadline - _monotonic())
                    await self._emit_status(
                        __event_emitter__,
                        f"Task {task_id} busy (HTTP 409); backing off {poll_interval}s...",
                        done=False,
                    )
                    await asyncio.sleep(min(float(poll_interval), remaining))
                    continue

                if poll_resp.status_code < 200 or poll_resp.status_code >= 300:
                    await self._emit_status(
                        __event_emitter__,
                        f"Polling failed for {task_id} (HTTP {poll_resp.status_code}).",
                        done=True,
                    )
                    return (
                        f"### Video Poll Error (Halted Without Re-Submitting)\n\n"
                        f"- **Task ID:** `{task_id}`\n"
                        f"- **HTTP Status:** `{poll_resp.status_code}`\n"
                        f"- **Details:** {poll_resp.text[:300]}\n\n"
                        f"Use `check_video_task(task_id=\"{task_id}\")` later instead of resubmitting."
                    )

                task_data = poll_resp.json()
                status = str(task_data.get("status", "")).strip().lower()

                if status in ("completed", "succeeded"):
                    video_url = _extract_video_url(task_data, task_id)
                    await self._emit_status(
                        __event_emitter__,
                        f"Video ready ({selected_model}, task {task_id}).",
                        done=True,
                    )
                    return (
                        f"### Video Generated Successfully\n\n"
                        f"- **Model:** `{selected_model}`\n"
                        f"- **Task ID:** `{task_id}`\n"
                        f"- **Resolution / Aspect / Duration:** `{payload['resolution']}` / `{payload['aspect_ratio']}` / `{payload.get('seconds', payload.get('duration'))}s`\n"
                        f"- **Video Link:** [Watch / Download MP4]({video_url})\n\n"
                        f"Direct URL: {video_url}"
                    )

                if status == "unverified":
                    await self._emit_status(
                        __event_emitter__,
                        f"Task {task_id} returned unverified; halted without re-submitting.",
                        done=True,
                    )
                    return (
                        f"### Video Task Unverified (Halted Safely — Do Not Resubmit)\n\n"
                        f"- **Model:** `{selected_model}`\n"
                        f"- **Task ID:** `{task_id}`\n"
                        f"- **Status:** `unverified`\n\n"
                        f"To prevent duplicate billing, this tool stopped without re-submitting. "
                        f"Call `check_video_task(task_id=\"{task_id}\")` later or inspect your dashboard at https://lxmone.xyz."
                    )

                if status == "failed":
                    err_detail = task_data.get("error") or task_data.get("message") or "Upstream generation failed."
                    await self._emit_status(
                        __event_emitter__,
                        f"Video task {task_id} failed.",
                        done=True,
                    )
                    return (
                        f"### Video Generation Failed\n\n"
                        f"- **Model:** `{selected_model}`\n"
                        f"- **Task ID:** `{task_id}`\n"
                        f"- **Status:** `failed`\n"
                        f"- **Reason:** {str(err_detail)[:400]}\n\n"
                        f"Failed jobs on lxmone.xyz are automatically refunded. No automatic resubmission was attempted."
                    )

                remaining = max(0.0, deadline - _monotonic())
                if remaining <= 0:
                    continue
                await asyncio.sleep(min(float(poll_interval), remaining))
        except Exception as exc:
            await self._emit_status(
                __event_emitter__,
                f"Video generation halted: {str(exc)[:100]}",
                done=True,
            )
            return f"Error in generate_video: {exc}"

    async def check_video_task(
        self,
        task_id: str,
        __event_emitter__: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> str:
        """
        Safely check the status and video URL of an existing lxmone.xyz video task without re-billing.

        :param task_id: Task ID returned by generate_video (must match ^[A-Za-z0-9._:-]{1,128}$).
        :return: Current task status and Markdown video link when completed.
        """
        clean_id = (task_id or "").strip()
        await self._emit_status(
            __event_emitter__,
            f"Checking lxmone.xyz video task {clean_id or '(invalid)'}...",
            done=False,
        )
        try:
            if not TASK_ID_PATTERN.match(clean_id):
                raise ValueError(
                    "Invalid task_id format. Expected 1-128 characters matching ^[A-Za-z0-9._:-]{1,128}$."
                )

            api_key = self._require_api_key()
            poll_url = f"{API_V1_BASE}/videos/{quote(clean_id, safe='')}"
            resp = await asyncio.to_thread(
                self._http_get,
                poll_url,
                self._auth_headers(api_key),
                min(self.valves.TIMEOUT_SECONDS, 30),
            )
            if resp.status_code < 200 or resp.status_code >= 300:
                await self._emit_status(
                    __event_emitter__,
                    f"Task lookup failed (HTTP {resp.status_code}).",
                    done=True,
                )
                return (
                    f"Error checking task `{clean_id}` on lxmone.xyz "
                    f"(HTTP {resp.status_code}): {resp.text[:300]}"
                )

            task_data = resp.json()
            status = str(task_data.get("status", "unknown")).strip().lower() or "unknown"
            await self._emit_status(
                __event_emitter__,
                f"Task {clean_id} status: {status}.",
                done=True,
            )

            if status in ("completed", "succeeded"):
                video_url = _extract_video_url(task_data, clean_id)
                return (
                    f"### Video Task Completed\n\n"
                    f"- **Task ID:** `{clean_id}`\n"
                    f"- **Status:** `completed`\n"
                    f"- **Video Link:** [Watch / Download MP4]({video_url})\n\n"
                    f"Direct URL: {video_url}"
                )

            if status == "unverified":
                return (
                    f"### Video Task Unverified\n\n"
                    f"- **Task ID:** `{clean_id}`\n"
                    f"- **Status:** `unverified`\n\n"
                    f"Do not blindly resubmit. Check https://lxmone.xyz or call `check_video_task` again later."
                )

            if status == "failed":
                err_detail = task_data.get("error") or task_data.get("message") or "Upstream generation failed."
                return (
                    f"### Video Task Failed\n\n"
                    f"- **Task ID:** `{clean_id}`\n"
                    f"- **Status:** `failed`\n"
                    f"- **Reason:** {str(err_detail)[:400]}\n\n"
                    f"Failed jobs on lxmone.xyz are automatically refunded."
                )

            return (
                f"### Video Task In Progress\n\n"
                f"- **Task ID:** `{clean_id}`\n"
                f"- **Status:** `{status}`\n\n"
                f"Call `check_video_task(task_id=\"{clean_id}\")` again shortly (no additional charge)."
            )
        except Exception as exc:
            await self._emit_status(
                __event_emitter__,
                f"Task lookup error: {str(exc)[:100]}",
                done=True,
            )
            return f"Error in check_video_task: {exc}"

    async def generate_image(
        self,
        prompt: str,
        model: str = "",
        size: str = "1024x1024",
        __event_emitter__: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> str:
        """
        Generate an AI image via lxmone.xyz (`seedream-5.5`, `gpt-image-2.6`, `nano-banana-3`).

        :param prompt: Image prompt description.
        :param model: Image model ID (defaults to Valves.DEFAULT_IMAGE_MODEL, usually "seedream-5.5").
        :param size: Output dimensions such as "1024x1024", "1792x1024", or "1024x1792".
        :return: Markdown image preview and direct URL.
        """
        selected_model = (model or "").strip() or self.valves.DEFAULT_IMAGE_MODEL
        await self._emit_status(
            __event_emitter__,
            f"Generating image with lxmone.xyz ({selected_model})...",
            done=False,
        )
        try:
            clean_prompt = (prompt or "").strip()
            if not clean_prompt:
                raise ValueError("Prompt is required for image generation.")
            if not _is_pure_ascii_model_id(selected_model):
                raise ValueError(
                    f"Invalid image model ID '{selected_model}'. Provide an ASCII lxmone.xyz model ID."
                )

            api_key = self._require_api_key()
            payload = {
                "model": selected_model,
                "prompt": clean_prompt,
                "size": (size or "1024x1024").strip(),
                "n": 1,
                "response_format": "url",
            }
            # Single-attempt billable POST: ZERO blind retries.
            resp = await asyncio.to_thread(
                self._http_post_once,
                f"{API_V1_BASE}/images/generations",
                self._auth_headers(api_key, json_body=True),
                payload,
                self.valves.TIMEOUT_SECONDS,
            )
            if resp.status_code < 200 or resp.status_code >= 300:
                await self._emit_status(
                    __event_emitter__,
                    f"Image generation failed (HTTP {resp.status_code}).",
                    done=True,
                )
                return (
                    f"lxmone.xyz image generation failed for `{selected_model}` "
                    f"(HTTP {resp.status_code}): {resp.text[:400]}"
                )

            body = resp.json()
            data_list = body.get("data") if isinstance(body, dict) else None
            first = data_list[0] if isinstance(data_list, list) and data_list else {}
            image_url = first.get("url") if isinstance(first, dict) else ""
            b64_json = first.get("b64_json") if isinstance(first, dict) else ""

            if image_url:
                await self._emit_status(
                    __event_emitter__,
                    f"Image generated successfully ({selected_model}).",
                    done=True,
                )
                return (
                    f"![Generated by {selected_model}]({image_url})\n\n"
                    f"- **Model:** `{selected_model}`\n"
                    f"- **Size:** `{payload['size']}`\n"
                    f"- **Direct Link:** [Open Full Image]({image_url})"
                )

            if b64_json:
                data_uri = f"data:image/png;base64,{b64_json}"
                await self._emit_status(
                    __event_emitter__,
                    f"Image generated successfully ({selected_model}).",
                    done=True,
                )
                return (
                    f"![Generated by {selected_model}]({data_uri})\n\n"
                    f"- **Model:** `{selected_model}`\n"
                    f"- **Size:** `{payload['size']}`"
                )

            await self._emit_status(
                __event_emitter__,
                "Unexpected image response from lxmone.xyz.",
                done=True,
            )
            return f"Unexpected response from lxmone.xyz /v1/images/generations: {str(body)[:300]}"
        except Exception as exc:
            await self._emit_status(
                __event_emitter__,
                f"Image generation error: {str(exc)[:100]}",
                done=True,
            )
            return f"Error in generate_image: {exc}"
