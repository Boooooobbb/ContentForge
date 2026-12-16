"""Find product artwork online, then composite the selected original over a generated scene."""

import asyncio
import base64
import re
from io import BytesIO
from typing import Any

import httpx
from fastapi import HTTPException
from PIL import Image, ImageDraw, ImageFilter, ImageOps
from starlette.concurrency import run_in_threadpool

from app.core.image_gen import decode_image
from app.core.model_settings import public_https_client

# The OpenAI release page has a Dock screenshot, not a standalone Skydive app listing.
_DOCK = (
    "https://images.ctfassets.net/kftzwdyauwt9/5ON8TpNvUDmxxaoyZikbxL/"
    "83fc5ad49b8283ebe1a28876ed9550f6/skydive-macos-dock-hover.png?w=960&q=90&fm=png"
)
_SKYDIVE = {
    "id": "skydive",
    "name": "Skydive",
    "publisher": "OpenAI",
    "source": "https://openai.com/index/meet-skydive/",
    "verified": True,
}
# Never infer publisher identity from search rank or a similar product name.
_KNOWN = {
    "chatgpt": ("6448311069", "OpenAI OpCo, LLC"),
    "deepseek": ("6737597349", "Hangzhou DeepSeek Artificial Intelligence Co., Ltd"),
    "gemini": ("6477489729", "Google LLC"),
    "claude": ("6473753684", "Anthropic PBC"),
    "grok": ("6670324846", "X Corp."),
}


async def _download(url: str, limit: int) -> bytes:
    try:
        target = httpx.URL(url)
        if target.scheme != "https" or target.port not in (None, 443) or target.userinfo:
            raise ValueError
        # Official artwork uses the same network settings as the store API. External
        # model outputs instead use the pinned public connection, without credentials.
        official = url == _DOCK or target.host.endswith(".mzstatic.com")
        async with (
            asyncio.timeout(15),
            httpx.AsyncClient(timeout=10) if official else public_https_client(10) as client,
            client.stream("GET", target) as response,
        ):
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes(65536):
                if len(data) + len(chunk) > limit:
                    raise ValueError
                data.extend(chunk)
            return bytes(data)
    except (ValueError, httpx.HTTPError, httpx.InvalidURL, TimeoutError, HTTPException) as exc:
        raise HTTPException(502, "无法读取封面素材，请检查图片来源或稍后再试。") from exc


def _open(data: bytes) -> Image.Image:
    try:
        with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > 16_000_000 or min(image.size) < 64:
                raise ValueError
            return image.convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(502, "封面素材尺寸或格式不受支持。") from exc


def _round_icon(icon: Image.Image) -> Image.Image:
    mask = Image.new("L", icon.size)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, icon.width - 1, icon.height - 1), radius=round(icon.width * 0.28), fill=255
    )
    return Image.composite(icon, Image.new("RGBA", icon.size), mask)


def _dock_icon(data: bytes) -> Image.Image:
    screenshot = _open(data)
    if screenshot.size != (960, 540):
        raise HTTPException(502, "官网截图尺寸已变化，已停止提取图标。")
    # Coordinates apply only to the content-addressed 960×540 image above.
    return _round_icon(screenshot.crop((321, 199, 621, 499)))


def _data_url(image: Image.Image, fmt: str) -> str:
    buf = BytesIO()
    image.save(buf, format=fmt, quality=96)
    return f"data:image/{fmt.lower()};base64," + base64.b64encode(buf.getvalue()).decode()


async def _store(path: str, **params: str) -> list[dict[str, Any]]:
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(
                f"https://itunes.apple.com/{path}", params={"country": "us", **params}
            )
            response.raise_for_status()
            rows = response.json()["results"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(502, "暂时无法查询 App Store，请稍后重试。") from exc
    results = []
    for row in rows:
        icon_id = str(row.get("trackId", ""))
        url = row.get("artworkUrl512") or row.get("artworkUrl100") or ""
        publisher = row.get("sellerName") or row.get("artistName")
        if not (
            icon_id.isdecimal()
            and row.get("trackName")
            and publisher
            and re.match(r"^https://[\w.-]+\.mzstatic\.com/", url)
        ):
            continue
        results.append(
            {
                "id": icon_id,
                "name": row["trackName"],
                "publisher": publisher,
                "source": f"https://apps.apple.com/us/app/id{icon_id}",
                "verified": (icon_id, publisher) in _KNOWN.values(),
                "preview": url,
            }
        )
    return results


async def search(product: str) -> list[dict[str, Any]]:
    query = product.strip().casefold()
    if not query:
        raise HTTPException(400, "请输入产品名。")
    if query in {"skydive", "openai skydive", "chatgpt skydive"}:
        icon = _dock_icon(await _download(_DOCK, 4_000_000))
        return [{**_SKYDIVE, "preview": _data_url(icon, "PNG")}]
    if query in _KNOWN:
        expected = _KNOWN[query][0]
        rows = await _store("lookup", id=expected)
        return [row for row in rows if row["id"] == expected]
    results = await _store("search", term=query, entity="software", limit="6")
    if not results:
        results = await _store("search", term=query, entity="macSoftware", limit="6")
    # For free-form terms the editor must explicitly choose a listing.
    return [{**item, "verified": False} for item in results]


async def prepare(icon_id: str) -> tuple[dict[str, Any], Image.Image]:
    if icon_id == "skydive":
        return _SKYDIVE, _dock_icon(await _download(_DOCK, 4_000_000))
    rows = await _store("lookup", id=icon_id)
    item = next((row for row in rows if row["id"] == icon_id), None)
    if item is None:
        raise HTTPException(409, "图标已不可用，请重新搜索。")
    icon = _open(await _download(item.pop("preview"), 4_000_000))
    if icon.width != icon.height:
        raise HTTPException(502, "应用图标比例异常，请重新选择。")
    return item, _round_icon(icon)


def palette(icon: Image.Image) -> str:
    """Give the background model actual accent colors without asking it to redraw the icon."""
    sample = icon.resize((48, 48)).convert("RGB").quantize(colors=6)
    colors = sample.getpalette()
    return "、".join(
        "#" + bytes(colors[i * 3 : i * 3 + 3]).hex()
        for _, i in sorted(sample.getcolors(), reverse=True)[:3]
    )


def _compose(data: bytes, icon: Image.Image, size: tuple[int, int]) -> str:
    background = ImageOps.fit(_open(data).convert("RGB"), size, method=Image.Resampling.LANCZOS)
    w, h = size
    side = round(min(w, h) * 0.48)
    badge = icon.resize((side, side), Image.Resampling.LANCZOS)
    x, y = (w - side) // 2, (h - side) // 2
    shadow = Image.new("L", size)
    shadow.paste(badge.getchannel("A"), (x, y + side // 16))
    shadow = shadow.filter(ImageFilter.GaussianBlur(side / 12)).point(lambda n: n * 0.28)
    background.paste((15, 26, 45), (0, 0, w, h), shadow)
    background.paste(badge, (x, y), badge)
    return _data_url(background, "WEBP")


async def compose(result: dict[str, Any], icon: Image.Image) -> None:
    url = result["image_url"]
    if url.startswith("data:"):
        _, data = decode_image(url.split(",", 1)[1])
    else:
        data = await _download(url, 12_000_000)
    size = (result["width"], result["height"])
    cover = await run_in_threadpool(_compose, data, icon, size)
    result["image_url"] = cover
    result["markdown_snippet"] = result["markdown_snippet"].replace(url, cover)
