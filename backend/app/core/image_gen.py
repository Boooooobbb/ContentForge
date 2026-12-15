"""Pluggable AI image generation abstraction (placeholder now, OpenAI-compatible API later)."""

from __future__ import annotations

import base64
import html as html_lib
import json
import logging
import re
import uuid
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import HTTPException

from app.core.config import settings
from app.core.model_settings import image_provider, model_http_client

logger = logging.getLogger(__name__)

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


def _normalize_images_endpoint(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    if cleaned.endswith("/images/generations"):
        return cleaned
    return f"{cleaned}/images/generations"


def _build_placeholder_svg_data_url(
    *,
    prompt: str,
    style_label: str,
    ratio_label: str,
    width: int,
    height: int,
) -> str:
    compact_prompt = re.sub(r"\s+", " ", (prompt or "").strip())
    line1 = compact_prompt[:34]
    line2 = compact_prompt[34:68] + ("…" if len(compact_prompt) > 68 else "")

    escaped_title = html_lib.escape(line1 or "AI 配图概念预览")
    escaped_sub = html_lib.escape(line2)
    escaped_meta = html_lib.escape(f"{ratio_label} · {style_label}")
    escaped_badge = html_lib.escape("AI 生图占位预览 · 接入生图 API 后自动出图")

    svg_width = width
    svg_height = height
    cx = svg_width // 2
    cy = svg_height // 2
    accent_y = max(44, int(svg_height * 0.14))

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_width}" height="{svg_height}" '
        f'viewBox="0 0 {svg_width} {svg_height}" role="img" aria-label="{escaped_title}">'
        f'<rect width="{svg_width}" height="{svg_height}" fill="#f4f1ea" />'
        f'<rect x="24" y="24" width="{svg_width - 48}" height="{svg_height - 48}" rx="18" '
        f'fill="#fdfbfa" stroke="#d1d1cd" stroke-width="2" />'
        f'<line x1="64" y1="{accent_y}" x2="{svg_width - 64}" y2="{accent_y}" '
        f'stroke="#e5e3de" stroke-width="1.5" />'
        f'<circle cx="{svg_width - 92}" cy="{svg_height - 92}" r="42" fill="#ece8df" />'
        f'<circle cx="{svg_width - 118}" cy="{svg_height - 112}" r="22" fill="#016a71" fill-opacity="0.14" />'
        f'<text x="64" y="{accent_y - 16}" fill="#016a71" font-family="system-ui,sans-serif" '
        f'font-size="18" font-weight="500">{escaped_badge}</text>'
        f'<text x="{cx}" y="{cy - 18}" text-anchor="middle" fill="#27251e" '
        f'font-family="system-ui,sans-serif" font-size="30" font-weight="500">{escaped_title}</text>'
        + (
            f'<text x="{cx}" y="{cy + 26}" text-anchor="middle" fill="#72706b" '
            f'font-family="system-ui,sans-serif" font-size="22">{escaped_sub}</text>'
            if escaped_sub
            else ""
        )
        + f'<text x="64" y="{svg_height - 54}" fill="#92918b" font-family="system-ui,sans-serif" '
        f'font-size="18">{escaped_meta}</text>'
        "</svg>"
    )
    encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


class ImageGeneratorClient(ABC):
    """Abstract interface for AI article illustration / cover generation."""

    @abstractmethod
    async def generate_image(
        self,
        *,
        prompt: str,
        style: str,
        aspect_ratio: str,
        usage: str,
        alt_text: str,
    ) -> dict[str, Any]:
        """Generate a cover or inline illustration and return structured metadata."""


class PlaceholderImageClient(ImageGeneratorClient):
    """Zero-dependency placeholder image generator until an external image API is connected."""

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
        width = int(ratio_cfg["width"])
        height = int(ratio_cfg["height"])

        resolved_alt = (alt_text or prompt).strip()[:80] or "文章配图"
        revised_prompt = f"{prompt.strip()} ({style_cfg['prompt_suffix']})"
        data_url = _build_placeholder_svg_data_url(
            prompt=prompt,
            style_label=style_cfg["label"],
            ratio_label=ratio_cfg["label"],
            width=width,
            height=height,
        )
        clean_alt_md = resolved_alt.replace("[", "").replace("]", "")

        return {
            "id": f"img_{uuid.uuid4().hex[:10]}",
            "provider": "placeholder",
            "is_placeholder": True,
            "image_url": data_url,
            "prompt": prompt.strip(),
            "revised_prompt": revised_prompt,
            "style": style,
            "aspect_ratio": aspect_ratio,
            "usage": usage,
            "width": width,
            "height": height,
            "alt_text": resolved_alt,
            "markdown_snippet": f"![{clean_alt_md}]({data_url})",
            "notice": "当前处于生图 API 预留占位模式；待填入专门生图 API 后将自动替换为真实高清配图。",
            "created_at": datetime.now(UTC).isoformat(),
        }


class OpenAICompatibleImageClient(ImageGeneratorClient):
    """Real OpenAI-compatible `/images/generations` client ready for future image provider."""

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
                detail="生图接口尚未完整配置 IMAGE_API_KEY 与 IMAGE_BASE_URL。",
            )

        composed_prompt = f"{prompt.strip()}. Style: {style_cfg['prompt_suffix']}."
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "prompt": composed_prompt,
            "n": 1,
            "size": ratio_cfg["openai_size"],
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
            raise HTTPException(
                status_code=502,
                detail=f"生图接口返回异常（HTTP {status}），请检查生图 API 的密钥、地址和模型名。",
            ) from exc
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
        if raw_url and is_safe_image_url(raw_url):
            final_url = raw_url
        elif b64_json:
            final_url = f"data:image/png;base64,{b64_json}"
        else:
            raise HTTPException(status_code=502, detail="生图接口返回的图片地址不可用。")

        resolved_alt = (alt_text or prompt).strip()[:80] or "AI 生成配图"
        clean_alt_md = resolved_alt.replace("[", "").replace("]", "")
        return {
            "id": f"img_{uuid.uuid4().hex[:10]}",
            "provider": self.model or "openai_compatible",
            "is_placeholder": False,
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
            "notice": None,
            "created_at": datetime.now(UTC).isoformat(),
        }


def get_image_config_status() -> dict[str, Any]:
    """Return non-secret image generation mode & supported presets."""
    provider = image_provider()
    return {
        "mode": "openai_compatible" if provider else "placeholder",
        "configured": provider is not None,
        "model": provider.model if provider else "",
        "supported_ratios": [
            {"value": key, "label": cfg["label"]}
            for key, cfg in SUPPORTED_IMAGE_RATIOS.items()
        ],
        "supported_styles": [
            {"value": key, "label": cfg["label"]}
            for key, cfg in SUPPORTED_IMAGE_STYLES.items()
        ],
    }


def get_image_generator_client() -> ImageGeneratorClient:
    """Return configured image client or clean placeholder client when API is unassigned."""
    provider = image_provider()
    if provider:
        return OpenAICompatibleImageClient(
            api_key=provider.api_key,
            base_url=provider.base_url,
            model=provider.model,
            timeout=settings.IMAGE_TIMEOUT_SECONDS,
        )
    return PlaceholderImageClient()
