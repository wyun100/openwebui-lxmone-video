# lxmone.xyz AI Video & Image Generator for Open WebUI

> **Builder Disclosure:** I maintain [lxmone.xyz](https://lxmone.xyz/) and this MIT-licensed Open WebUI community tool. Below you will find transparent USD pricing, exact API behavior, and an honest note on when alternative providers such as fal.ai or Replicate may fit your stack better.

Generate flagship AI videos (**Seedance 2.6 4K**, **Wan 3.0**, **MiniMax H3**, **Kling 4.5 Preview**, **PixVerse V7**, **HappyWan**) and images (**Seedream 5.5**, **GPT-Image-2.6**, **Nano Banana 3**), plus inspect live zero-auth USD pricing directly inside **Open WebUI** using a single [lxmone.xyz](https://lxmone.xyz/) API key.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Open WebUI](https://img.shields.io/badge/Open%20WebUI-%3E%3D0.5.0-brightgreen.svg)](https://openwebui.com/)

---

## Key Features

- **Zero-Auth Live USD Pricing (`list_live_models_and_pricing`):** Query live available models and transparent USD rates from `https://lxmone.xyz/api/v1/docs/model-catalog?lang=en` before configuring an API key or spending a cent. Automatically filters out any non-ASCII model IDs.
- **All 5 Seedance 2.6 Lines + Frontier Video Models (`generate_video`):** Routes `seedance-2.6`, `seedance-2.6-flash`, `seedance-2.6-flash-t`, `seedance-2.6-g`, `seedance-2.6-t`, `wan3.0-video`, `wan3.0-fixed`, `minimax-h3-8s`, `minimax-h3-15s`, `minimax-h3-30s`, `kling-4.5-preview`, `pixverse-v7`, and `happywan` with per-model parameter validation (`seconds` vs `duration`, resolution checks, HTTPS-only guards, and max-frame limits).
- **Double-Billing Safety:** Strictly single-attempt `POST /v1/videos` and `POST /v1/images/generations` with **zero blind retries**, automatic HTTP `429` (`Retry-After`) and `409` polling backoff, and clean non-resubmit halts on `unverified` or `timeout` states returning `task_id`.
- **Idempotent Task Lookup (`check_video_task`):** Resume checking any previously submitted `task_id` without incurring another charge.
- **Image Generation (`generate_image`):** Create images directly in chat via `seedream-5.5`, `gpt-image-2.6`, and `nano-banana-3` with inline Markdown previews.
- **SSRF-Safe by Design:** Strictly pins all API calls to `https://lxmone.xyz` (no arbitrary base URL overrides) and validates `task_id` format (`^[A-Za-z0-9._:-]{1,128}$`) plus public HTTPS reference URLs.
- **Live Open WebUI Status Events:** Emits real-time status updates via `__event_emitter__` and always terminates with `"done": True` on completion or error.

---

## 3-Step Install in Open WebUI

1. **Create the Tool:** Open your Open WebUI instance -> **Workspace** -> **Tools** -> click **`+`** (Create New Tool), then copy and paste the full contents of [`openwebui_lxmone_video_tool.py`](openwebui_lxmone_video_tool.py) and click **Save**.
2. **Configure Valves:** Click the **Valves** (gear icon) next to the saved tool and paste your `LXMONE_API_KEY` from [lxmone.xyz](https://lxmone.xyz/). Optional valves let you customize `DEFAULT_VIDEO_MODEL` (`seedance-2.6`), `DEFAULT_IMAGE_MODEL` (`seedream-5.5`), `POLL_INTERVAL_SECONDS` (`8`), `MAX_WAIT_SECONDS` (`420`), and `TIMEOUT_SECONDS` (`60`).
3. **Enable in Chat:** Start a chat, toggle **lxmone.xyz AI Video & Image Generator** on in the chat toolbar (or attach it to a Model preset), and ask:
   - *"Check live lxmone.xyz video pricing for Seedance 2.6 and MiniMax H3."* (works even before adding an API key!)
   - *"Generate a 5-second 4K 16:9 video with seedance-2.6 of an astronaut walking across bioluminescent dunes at dusk."*
   - *"Generate a 1024x1024 product photo with seedream-5.5 of a minimalist matte-black espresso machine on travertine stone."*

---

## Live Transparent USD Pricing (Verified 2026-12-27)

For real-time rates, multi-shot budgeting, and service health:
- **Seedance 2.6 API Guide:** https://lxmone.xyz/models/seedance-2-6-api
- **Full Live Pricing Table:** https://lxmone.xyz/pricing
- **AI Video API Cost Calculator:** https://lxmone.xyz/tools/ai-video-api-cost-calculator
- **Live Service Status:** https://lxmone.xyz/status

### Video Models

| Model ID | Billing Mode | Verified USD Price | Key Constraints & Capabilities |
| --- | --- | --- | --- |
| `seedance-2.6` | Per second | **720p `$0.0552/s`**, **1080p `$0.0993/s`**, **4K `$0.1214/s`** | 5–30s, `seconds` key, native audio, up to 50 multimodal assets |
| `seedance-2.6-flash` | Per second | **From `$0.0398/s`** (480p `$0.0398/s`, 720p `$0.0486/s`, 1080p `$0.0993/s`) | 4–30s, fast relay line, up to 20 multimodal assets |
| `seedance-2.6-flash-t` | Flat rate | **`$0.7721` flat** | 4–30s, 480p/720p, public HTTPS URLs only, no reference videos |
| `seedance-2.6-g` | Per second | **From `$0.0993/s`** (720p `$0.0993/s`, 1080p `$0.2978/s`, 4K `$0.4632/s`) | 4–30s, official-relay line, first/last frames & video extend/edit |
| `seedance-2.6-t` | Flat rate | **`$1.4339` flat** | 4–30s, fixed 720p, native audio, up to 50 multimodal assets |
| `wan3.0-video` | Per second | **From `$0.0332/s`** (480p `$0.0332/s`, 720p `$0.0573/s`, 1080p `$0.0773/s`) | 4–30s, multimodal image/video/audio reference |
| `wan3.0-fixed` | Flat rate | **`$1.2132` flat** | 5–30s, 720p/1080p, native audio, public HTTPS URLs |
| `minimax-h3-8s` | Flat rate | **`$0.0662` flat** | 2–8s, 480p/720p/1080p/2K, native audio-video |
| `minimax-h3-15s` | Flat rate | **`$0.0882` flat** | 2–15s, 720p, native audio-video |
| `minimax-h3-30s` | Flat rate | **`$0.1323` flat** | Fixed 30s seamless two-segment clip, 720p, native audio-video |
| `kling-4.5-preview` | Per second | **From `$0.0552/s`** (480p `$0.0552/s`, 1080p `$0.1214/s`) | 10–45s, 480p/1080p only, public HTTPS URLs only, max 2 frames |
| `pixverse-v7` | Per second | **From `$0.0552/s`** (480p `$0.0552/s`, 720p `$0.0773/s`, 1080p `$0.1059/s`, 2K `$0.15/s`) | 4–60s, native audio, public HTTPS URLs |
| `happywan` | Per second | **From `$0.0398/s`** (480p `$0.0398/s`, 720p `$0.0552/s`, 1080p `$0.1059/s`) | 4–45s, `seconds` key, public HTTPS URLs |

### Image Models

| Model ID | Billing Mode | Verified USD Price | Highlights |
| --- | --- | --- | --- |
| `seedream-5.5` | Per image | **`$0.0264 / img`** | High-detail 1K/2K image generation & multi-reference fusion |
| `gpt-image-2.6` | Per image | **`$0.0044 / img`** | High-volume OpenAI-compatible generation across 1K/2K/4K |
| `nano-banana-3` | Per image | **`$0.0441 / img`** | Native 1K–8K output and RGBA transparency support |

---

## Billing Transparency & Honest Provider Trade-Offs

- **How Billing Works on lxmone.xyz:** Pay-as-you-go via **on-chain USDT / USDC (starting from $2)**, no monthly subscription fee, credits never expire, and failed upstream jobs are automatically refunded.
- **When fal.ai or Replicate May Fit Better:** If your team requires corporate credit-card invoicing, enterprise SOC 2 / BAA contracts, custom fine-tuned LoRA hosting, or dedicated private GPU deployments for open-weights models, **fal.ai** and **Replicate** shine in those areas. `lxmone.xyz` focuses on low-friction pay-as-you-go USD API access to frontier video and image lines (including Seedance 2.6, Wan 3.0, MiniMax H3, Kling 4.5, and Seedream 5.5) under one unified OpenAI-compatible key.

---

## Local Verification & Unit Tests

```bash
python -m unittest discover -s tests -v
```

---

## Official `lxmone.xyz` Open-Source Ecosystem

| Integration | Install / Live Listing | Source Repository |
| --- | --- | --- |
| **Dify Marketplace Plugin** | [Official Dify Marketplace](https://marketplace.dify.ai/plugin/wyun100/lxmone_video_api) | [wyun100/dify-plugin-lxmone](https://github.com/wyun100/dify-plugin-lxmone) |
| **MCP Server & Agent Skill** | `npx -y lxmone-mcp-server` / `https://lxmone.xyz/mcp` | [wyun100/lxmone-mcp-server](https://github.com/wyun100/lxmone-mcp-server) |
| **ComfyUI Custom Nodes + 4K Workflows** | `comfy node install comfyui-wanyou-api` · [Civitai](https://civitai.com/models/3096791) | [wyun100/ComfyUI-WanYou-API](https://github.com/wyun100/ComfyUI-WanYou-API) |
| **n8n Community Node & 4 Templates** | `npm install n8n-nodes-lxmone` | [wyun100/n8n-nodes-lxmone](https://github.com/wyun100/n8n-nodes-lxmone) |
| **Seedance 2.6 Python / TS / cURL Examples** | Live Cost Calculator: [lxmone.xyz](https://lxmone.xyz/tools/ai-video-api-cost-calculator?utm_source=github) | [wyun100/seedance-2.6-api-examples](https://github.com/wyun100/seedance-2.6-api-examples) |

---

## Support & Links

- **Email:** `support@lxmone.xyz`
- **Telegram:** `@canxueone`
- **GitHub:** [wyun100](https://github.com/wyun100)
- **Live Status:** https://lxmone.xyz/status

## License

[MIT](LICENSE)
