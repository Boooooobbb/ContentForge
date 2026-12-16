"""No live model charges or public network calls during cover tests."""

from io import BytesIO

import httpx
from PIL import Image, ImageDraw

from app.modules.studio import cover_icons, service

ICONS = "/api/v1/studio/cover-icons"
GENERATE = "/api/v1/studio/generate-image"


def png(image):
    out = BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_original_overlay_and_saved_source(client, monkeypatch):
    dock = Image.new("RGB", (960, 540), "green")
    ImageDraw.Draw(dock).rectangle((321, 199, 620, 498), fill="blue")
    prompts = []

    async def artwork(url, limit):
        assert url == cover_icons._DOCK
        return png(dock)

    class Generator:
        async def generate_image(self, **options):
            prompts.append(options["prompt"])
            data = cover_icons._data_url(Image.new("RGB", (600, 400), "white"), "PNG")
            return {
                "id": "img_1",
                "image_url": data,
                "width": 1200,
                "height": 510,
                "markdown_snippet": f"![test]({data})",
            }

    monkeypatch.setattr(cover_icons, "_download", artwork)
    monkeypatch.setattr(service, "get_image_generator_client", Generator)
    (item,) = client.get(ICONS, params={"product": "OpenAI Skydive"}).json()["data"]
    assert item["verified"] and item["preview"].startswith("data:image/png;")
    assert not prompts
    article = client.get("/api/v1/articles").json()["data"]["items"][0]["id"]
    request = {
        "article_id": article,
        "usage": "cover",
        "aspect_ratio": "2.35:1",
        "prompt": "封面",
        "cover_icon_id": item["id"],
    }
    response = client.post(GENERATE, json=request)
    assert response.is_success, response.text
    record = response.json()["data"]
    assert record["prompt"] == "封面" and "不要绘制任何图标" in prompts[0]
    assert "preview" not in record["cover_icon"] and "data:image" not in response.text
    assert record["image_url"] in record["markdown_snippet"]
    saved = client.get(f"/api/v1/studio/articles/{article}/images").json()["data"][0]
    assert saved["cover_icon"]["source"] == item["source"]
    asset = client.get(record["image_url"])
    assert asset.headers["content-type"] == "image/webp"
    with Image.open(BytesIO(asset.content)) as cover:
        assert cover.size == (1200, 510)
        assert cover.getpixel((600, 255))[2] > 245
        assert cover.getpixel((600, 255))[0] < 10
        assert min(cover.getpixel((0, 0))) > 245
    dock = Image.new("RGB", (200, 100))
    assert client.post(GENERATE, json=request).status_code == 502
    assert client.post(GENERATE, json={**request, "usage": "inline"}).status_code == 400
    assert (
        client.post(GENERATE, json={**request, "cover_icon_id": "https://example.org"}).status_code
        == 422
    )
    assert len(prompts) == 1


def test_store_candidates_require_matching_publisher(client, monkeypatch):
    monkeypatch.setattr(service, "get_image_generator_client", object)
    row = {
        "trackId": 6448311069,
        "trackName": "ChatGPT",
        "sellerName": "Unrelated",
        "artworkUrl512": "https://is1-ssl.mzstatic.com/image/thumb/icon.jpg",
    }

    async def send(self, request):
        assert "authorization" not in request.headers
        assert request.url.host == "itunes.apple.com"
        return httpx.Response(
            200, json={"results": [row, {**row, "artworkUrl512": "https://example.org/image.jpg"}]}
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    (candidate,) = client.get(ICONS, params={"product": "ChatGPT"}).json()["data"]
    assert candidate["verified"] is False
    row["sellerName"] = "OpenAI OpCo, LLC"
    (official,) = client.get(ICONS, params={"product": "ChatGPT"}).json()["data"]
    assert official["verified"] is True
    (generic,) = client.get(ICONS, params={"product": "Chat"}).json()["data"]
    assert not generic["verified"]
    assert (
        client.post(
            GENERATE, json={"usage": "cover", "prompt": "test", "cover_icon_id": "123456"}
        ).status_code
        == 409
    )
