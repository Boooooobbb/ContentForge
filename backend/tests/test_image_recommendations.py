import asyncio
import base64
import json
from io import BytesIO

import httpx
import pytest
from fastapi import HTTPException
from PIL import Image

from app.core.llm import OpenAICompatibleLLMClient
from app.modules.sources import stories
from app.modules.studio import image_recommendations as rec

PATH = "/api/v1/studio/events/1/recommend-images"
PREPARE = "/api/v1/studio/events/1/image-candidates"


@pytest.fixture(autouse=True)
def isolate_galleries():
    rec._cache.clear()
    yield
    rec._cache.clear()


def _photo(key, name):
    return {
        "id": key + name,
        "url": f"https://example.org/{name}.png",
        "thumbnail": "https://aihot.news/api/img-proxy?u=" + name,
        "alt": name,
    }


def _png(color):
    buf = BytesIO()
    Image.new("RGB", (200, 120), color).save(buf, format="PNG")
    return buf.getvalue()


async def _story(db, material_id):
    return {
        "title": "新品",
        "summary": "展示操作流程",
        "report_count": 4,
        "reports": [
            {"key": key, "source": source, "primary": key == "c"}
            for key, source in [("a", "甲"), ("b", "甲"), ("c", "乙"), ("d", "丙")]
        ],
    }


def test_compares_all_reports_and_only_selects_real_images(client, monkeypatch):
    loaded, calls = [], []

    async def brief(key):
        loaded.append(key)
        if key == "d":
            raise HTTPException(502, "unavailable")
        names = {"a": ["red", "bad"], "b": ["blue", "copy"], "c": ["red", "green"]}
        return {"images": [_photo(key, name) for name in names[key]]}

    async def handle(self, request):
        if request.url.host == "aihot.news":
            name = request.url.params["u"]
            assert "Authorization" not in request.headers
            if name == "bad":
                return httpx.Response(200, content=b"invalid image")
            return httpx.Response(200, content=_png("blue" if name == "copy" else name))
        calls.append(request)
        payload = json.loads(request.content)
        assert payload["model"] == "vision"
        system, user = payload["messages"]
        assert "CF_IMAGE_" not in system["content"]
        text, sheet = user["content"]
        assert "实测" in text["text"] and "亮点" in text["text"]
        assert "https://" not in text["text"]
        data = base64.b64decode(sheet["image_url"]["url"].split(",")[1])
        with Image.open(BytesIO(data)) as image:
            assert image.size == (960, 232)
        picks = [
            {"index": True, "reason": "错误类型"},
            {"index": 99, "reason": "越界"},
            {"index": 2, "reason": "展示操作", "url": "https://invalid.example/fake"},
            {"index": 2, "reason": "重复"},
            {"index": 1, "reason": "呈现亮点"},
        ]
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"picks": picks})}}]}
        )

    monkeypatch.setattr(stories, "story", _story)
    monkeypatch.setattr(stories, "brief", brief)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    model = OpenAICompatibleLLMClient("test", "https://example.org/v1", "vision")
    monkeypatch.setattr(rec, "get_llm_client", lambda: model)
    counts = client.get(PREPARE).json()["data"]
    assert counts["image_count"] == 3 and not calls and "sheets" not in counts
    response = client.post(
        PATH, json={"selected_keys": ["a"], "personal_viewpoint": "实测", "outline": "亮点"}
    )
    assert response.status_code == 200
    assert "vision;dur=" in response.headers["server-timing"]
    result = response.json()["data"]
    assert sorted(loaded) == list("abcd") and len(calls) == 1
    assert result["image_count"] == 3
    assert result["report_count"] == 3
    assert result["skipped_reports"] == result["skipped_images"] == 1
    assert result["items"] == [
        {**_photo("b", "blue"), "source": "甲", "reportKey": "b", "reason": "展示操作"},
        {**_photo("a", "red"), "source": "甲", "reportKey": "a", "reason": "呈现亮点"},
    ]
    # Reuse only public pixels and re-evaluate the chosen publisher for each request.
    other = client.post(PATH, json={"personal_viewpoint": "实测", "outline": "亮点"}).json()["data"]
    assert other["items"][1]["reportKey"] == "c"
    assert len(calls) == 2 and sorted(loaded) == list("abcd")


def test_all_useful_picks_survive_large_reports_and_multiple_batches(client, monkeypatch):
    sizes = []

    async def read(path):
        names = range(146) if path.endswith("/a") else []
        return '<meta name="description" content="图集">' + "".join(
            f'<img src="/api/img-proxy?u=https://example.org/{i}.png" alt="{i}">'
            for i in names
        )

    async def preview(client, thumbnail, limit):
        number = int(thumbnail.rsplit("/", 1)[1].split(".")[0])
        # An identical image across the batch boundary must only be shown once.
        return _png((0 if number == 144 else number, 0, 0))

    async def compare(prompt, content, *, max_tokens, draft_layout):
        assert "最多三张" not in prompt and not draft_layout
        captions = json.loads(content[0]["text"])["图集"]
        sizes.append(len(captions))
        assert max_tokens >= 40 * len(captions)
        return {"picks": [{"index": c["index"], "reason": c["图注"]} for c in captions]}

    model = OpenAICompatibleLLMClient("test", "https://example.org/v1", "vision")
    monkeypatch.setattr(stories, "story", _story)
    monkeypatch.setattr(stories, "brief", stories._load_brief)
    monkeypatch.setattr(stories, "_read", read)
    monkeypatch.setattr(rec, "read_preview", preview)
    monkeypatch.setattr(model, "_call_json", compare)
    monkeypatch.setattr(rec, "get_llm_client", lambda: model)
    result = client.post(PATH, json={}).json()["data"]
    assert sorted(sizes) == [1, 144]
    assert result["image_count"] == 145 and result["skipped_images"] == 0
    assert [item["reason"] for item in result["items"]] == [str(i) for i in [*range(144), 145]]
    assert result["items"][-1]["url"] == "https://example.org/145.png"


def test_no_pictures_no_model_call(client, monkeypatch):
    async def brief(key):
        return {"images": [{**_photo(key, "red"), "thumbnail": "http://127.0.0.1/"}]}

    monkeypatch.setattr(stories, "story", _story)
    monkeypatch.setattr(stories, "brief", brief)
    monkeypatch.setattr(rec, "get_llm_client", lambda: 1 / 0)
    result = client.post(PATH, json={}).json()["data"]
    assert not result["items"] and result["image_count"] == 0
    assert result["skipped_images"] == 1
    assert not rec._cache
    assert client.post(PATH, json={"selected_keys": ["a"] * 51}).status_code == 422


def test_warmup_overlaps_downloads_and_joins_active_work(monkeypatch):
    async def run():
        event = await _story(None, 1)
        started = asyncio.Event()
        downloads = []

        async def brief(key):
            if key == "b":
                await asyncio.wait_for(started.wait(), 2)
            return {"images": [_photo(key, "red")]}

        async def preview(client, thumbnail, limit):
            downloads.append(thumbnail)
            started.set()
            return _png("red")

        monkeypatch.setattr(stories, "brief", brief)
        monkeypatch.setattr(rec, "read_preview", preview)
        first, second = await asyncio.gather(rec._gallery(1, event), rec._gallery(1, event))
        assert first is second and first.counts["report_count"] == 4
        assert len(downloads) == 1 and not rec._pending
        event["reports"].pop()
        assert await rec._gallery(1, event) is not first
        assert len(downloads) == 2

    asyncio.run(run())


def test_large_gallery_keeps_all_candidates_on_smaller_sheets():
    tiles = [Image.new("RGBA", (312, 200), "white") for _ in range(41)]
    sheets = rec._sheets(tiles)
    assert len(sheets) == 3
    for sheet, height in zip(sheets, (768, 768, 576), strict=True):
        with Image.open(BytesIO(base64.b64decode(sheet.split(",")[1]))) as image:
            assert image.size == (1024, height)
