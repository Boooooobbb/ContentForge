import base64
import json
from io import BytesIO

import httpx
from fastapi import HTTPException
from PIL import Image

from app.core.llm import OpenAICompatibleLLMClient
from app.modules.sources import stories
from app.modules.studio import image_recommendations as rec

PATH = "/api/v1/studio/events/1/recommend-images"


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
    response = client.post(
        PATH, json={"selected_keys": ["a"], "personal_viewpoint": "实测", "outline": "亮点"}
    )
    assert response.status_code == 200
    result = response.json()["data"]
    assert sorted(loaded) == list("abcd") and len(calls) == 1
    assert result["image_count"] == 3
    assert result["report_count"] == 3
    assert result["skipped_reports"] == result["skipped_images"] == 1
    assert result["items"] == [
        {**_photo("b", "blue"), "source": "甲", "reportKey": "b", "reason": "展示操作"},
        {**_photo("a", "red"), "source": "甲", "reportKey": "a", "reason": "呈现亮点"},
    ]


def test_no_pictures_no_model_call(client, monkeypatch):
    async def brief(key):
        return {"images": [{**_photo(key, "red"), "thumbnail": "http://127.0.0.1/"}]}

    monkeypatch.setattr(stories, "story", _story)
    monkeypatch.setattr(stories, "brief", brief)
    monkeypatch.setattr(rec, "get_llm_client", lambda: 1 / 0)
    result = client.post(PATH, json={}).json()["data"]
    assert not result["items"] and result["image_count"] == 0
    assert result["skipped_images"] == 1
    assert client.post(PATH, json={"selected_keys": ["a"] * 51}).status_code == 422
