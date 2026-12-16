"""OpenAI-compatible image generation with per-request provider selection."""

from __future__ import annotations

import base64
import binascii
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import HTTPException

from app.core.config import settings
from app.core.model_settings import active_provider, model_http_client

SUPPORTED_IMAGE_RATIOS: dict[str, dict[str, Any]] = {
    "2.35:1": {
        "label": "2.35:1 公众号封面",
        "width": 1200,
        "height": 510,
        "openai_size": "1792x1024",
    },
    "16:9": {
        "label": "16:9 横版插图",
        "width": 1280,
        "height": 720,
        "openai_size": "1792x1024",
    },
    "4:3": {
        "label": "4:3 卡片配图",
        "width": 1024,
        "height": 768,
        "openai_size": "1024x1024",
    },
    "1:1": {
        "label": "1:1 方形配图",
        "width": 1024,
        "height": 1024,
        "openai_size": "1024x1024",
    },
}

SUPPORTED_IMAGE_STYLES: dict[str, dict[str, str]] = {
    "editorial_minimal": {
        "label": "编辑极简",
        "prompt_suffix": "warm scholarly editorial minimal illustration, clean paper grain texture, muted ink and teal accents, high readability, no cluttered text",
    },
    "tech_diagram": {
        "label": "信息概念图",
        "prompt_suffix": "clean editorial conceptual diagram, architectural clarity, warm paper palette, balanced geometry, no gibberish labels",
    },
    "warm_illustration": {
        "label": "暖调插画",
        "prompt_suffix": "warm hand-drawn editorial gouache illustration, understated literary magazine aesthetic, soft natural light",
    },
    "photo_clean": {
        "label": "质感摄影",
        "prompt_suffix": "minimalist editorial studio photography, natural daylight, warm neutral background, shallow depth of field",
    },
}

SUPPORTED_IMAGE_USAGES = {"cover", "inline", "diagram"}

_SAFE_IMAGE_URL_RE = re.compile(
    r"^(https?://[^\s<>\"]+|data:image/(?:png|jpeg|jpg|webp|svg\+xml);base64,[A-Za-z0-9+/=]+)$",
    re.IGNORECASE,
)


def is_safe_image_url(url: str) -> bool:
    """Allow http(s) URLs and strict base64 raster/SVG image data URLs."""
    return bool(_SAFE_IMAGE_URL_RE.match((url or "").strip()))


def decode_image(encoded: str) -> tuple[str, bytes]:
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(502, "生图接口返回的图片编码无效。") from exc
    mime = image_mime(data)
    if not mime:
        raise HTTPException(502, "生图接口未返回 PNG、JPEG 或 WebP 图片。")
    return mime, data


def image_mime(data: bytes | bytearray) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _normalize_images_endpoint(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    if cleaned.endswith("/images/generations"):
        return cleaned
    return f"{cleaned}/images/generations"


class OpenAICompatibleImageClient:
    """OpenAI-compatible image generation client."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout: float = 90.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.strip().rstrip("/")
        self.model = model.strip()
        self.timeout = timeout

    async def generate_image(
        self,
        *,
        prompt: str,
        style: str,
        aspect_ratio: str,
        usage: str,
        alt_text: str,
    ) -> dict[str, Any]:
        ratio_cfg = SUPPORTED_IMAGE_RATIOS[aspect_ratio]
        style_cfg = SUPPORTED_IMAGE_STYLES[style]
        endpoint = _normalize_images_endpoint(self.base_url)

        if not self.api_key or not endpoint:
            raise HTTPException(
                status_code=503,
                detail="请先在侧栏设置中配置生图 API。",
            )

        composed_prompt = f"{prompt.strip()}. Style: {style_cfg['prompt_suffix']}."
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "prompt": composed_prompt,
            "n": 1,
            "size": (
                "1536x1024"
                if "gpt-image" in self.model.lower() and aspect_ratio != "1:1"
                else ratio_cfg["openai_size"]
            ),
        }
        if self.model:
            payload["model"] = self.model

        try:
            async with model_http_client("image", self.timeout) as client:
                response = await client.post(endpoint, headers=headers, json=payload)
                response.raise_for_status()
                body = response.json()
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=504,
                detail=f"生图接口响应超时（超过 {int(self.timeout)} 秒），请稍后重试。",
            ) from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            hint = {
                401: "鉴权失败，请检查生图 API Key。",
                402: "额度不足，请检查生图账户余额。",
                403: "请确认密钥有权使用该生图模型。",
                404: "请核对接口地址和模型名，需支持 /images/generations。",
                429: "请求受限，请检查额度或稍后再试。",
            }.get(status, "请检查生图 API 的密钥、地址和模型名。")
            raise HTTPException(502, f"生图接口返回 HTTP {status}。{hint}") from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"无法连接生图接口（{self.base_url}），请检查网络或地址配置。",
            ) from exc
        except (json.JSONDecodeError, ValueError) as exc:
            raise HTTPException(
                status_code=502,
                detail="生图接口返回格式非有效 JSON，请稍后重试。",
            ) from exc

        items = body.get("data") if isinstance(body, dict) else None
        if not isinstance(items, list) or not items or not isinstance(items[0], dict):
            raise HTTPException(status_code=502, detail="生图接口未返回有效图片数据。")

        first = items[0]
        raw_url = str(first.get("url") or "").strip()
        b64_json = str(first.get("b64_json") or "").strip()
        if raw_url.startswith("data:image/") and ";base64," in raw_url:
            b64_json = raw_url.split(",", 1)[1]
        if b64_json:
            mime, _ = decode_image(b64_json)
            final_url = f"data:{mime};base64,{b64_json}"
        elif raw_url.startswith(("https://", "http://")) and is_safe_image_url(raw_url):
            final_url = raw_url.replace("(", "%28").replace(")", "%29")
        else:
            raise HTTPException(status_code=502, detail="生图接口返回的图片地址不可用。")

        resolved_alt = (alt_text or prompt).strip()[:80] or "AI 生成配图"
        clean_alt_md = resolved_alt.replace("[", "").replace("]", "")
        return {
            "id": f"img_{uuid.uuid4().hex}",
            "provider": self.model or "openai_compatible",
            "image_url": final_url,
            "prompt": prompt.strip(),
            "revised_prompt": str(first.get("revised_prompt") or composed_prompt),
            "style": style,
            "aspect_ratio": aspect_ratio,
            "usage": usage,
            "width": int(ratio_cfg["width"]),
            "height": int(ratio_cfg["height"]),
            "alt_text": resolved_alt,
            "markdown_snippet": f"![{clean_alt_md}]({final_url})",
            "created_at": datetime.now(UTC).isoformat(),
        }


def get_image_config_status() -> dict[str, Any]:
    """Return non-secret image generation mode & supported presets."""
    provider = active_provider("image")
    return {
        "mode": "openai_compatible" if provider else "unconfigured",
        "configured": provider is not None,
        "model": provider.model if provider else "",
        "supported_ratios": [
            {"value": key, "label": cfg["label"]} for key, cfg in SUPPORTED_IMAGE_RATIOS.items()
        ],
        "supported_styles": [
            {"value": key, "label": cfg["label"]} for key, cfg in SUPPORTED_IMAGE_STYLES.items()
        ],
    }


def get_image_generator_client() -> OpenAICompatibleImageClient:
    provider = active_provider("image")
    if provider:
        return OpenAICompatibleImageClient(
            api_key=provider.api_key,
            base_url=provider.base_url,
            model=provider.model,
            timeout=settings.IMAGE_TIMEOUT_SECONDS,
        )
    raise HTTPException(503, "请先在侧栏设置中配置生图 API。")
