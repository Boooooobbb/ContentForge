"""Rank sync populates public report previews independently of the worker serving the editor."""

from contextlib import contextmanager
from datetime import timedelta
from io import BytesIO

from fastapi import HTTPException
from PIL import Image

from app.core.database import get_db
from app.core.material_retention import clean_materials
from app.core.models import RuntimeKV, Source, utcnow
from app.core.seed import AIHOT_HOT_URL
from app.main import app
from app.modules.sources import report_cache, service, stories
from app.modules.studio import image_recommendations as rec


def test_ranking_warms_only_top_four_and_editor_reuses_images(client, monkeypatch):
    with contextmanager(app.dependency_overrides[get_db])() as db:
        source = Source(name="AIHOT", source_type="rss", url=AIHOT_HOT_URL)
        db.add(source)
        db.commit()
        source_id = source.id

    def clear_workers():
        stories._cache.clear()
        rec._cache.clear()

    clear_workers()
    calls, photos = [], []
    ranks = [
        {"title": f"事件{i}", "url": f"https://aihot.news/items/event{i}",
         "rank": i, "source_count": 1, "latest": "12-15 12:01", "story_id": f"{i:036d}"}
        for i in range(1, 6)
    ]

    async def feed(source, **kwargs):
        return ranks, "live", None, {}

    async def read(path):
        calls.append(path)
        if path.startswith("/api/v1/agent/stories/"):
            rank = int(path.split("?")[0].rsplit("/", 1)[1])
            return (f"事件：事件{rank}\n1 篇报道 · 1 个信源\n报道时间线\n"
                    f"1. 12-15 12:00 · 媒体 · [原文](https://aihot.news/items/r{rank})")
        if path == "/items/r4" or (path == "/items/r3" and calls.count(path) == 1):
            raise HTTPException(502, "one failed report")
        return '<meta property="og:description" content="报道摘要">' + "".join(
            f'<img src="/api/img-proxy?u=https://cdn.example.org/{i}.png" alt="截图">'
            for i in range(8)
        )

    async def download(client, url, limit):
        photos.append(url)
        i = int(url.rsplit("/", 1)[1].split(".")[0])
        if i in (6, 7):
            return b"invalid"
        out = BytesIO()
        Image.new("RGB", (600, 400), (i * 30, 0, 0)).save(out, format="PNG")
        return out.getvalue()

    async def original(url):
        if not url.endswith("6.png"):
            return None
        out = BytesIO()
        Image.new("RGB", (600, 400), "blue").save(out, format="PNG")
        return "image/png", out.getvalue()

    monkeypatch.setattr(report_cache, "fetch_image", original)
    monkeypatch.setattr(service, "_fetch_feed_items", feed)
    monkeypatch.setattr(service.state_store, "record_source_fetch_result", lambda **kw: None)
    monkeypatch.setattr(stories, "_read", read)
    monkeypatch.setattr(report_cache, "read_preview", download)
    monkeypatch.setattr(rec, "get_llm_client", lambda: 1 / 0)
    result = client.post("/api/v1/topics/cluster", json={"refresh": True})
    assert result.status_code == 200
    topics = result.json()["data"]
    assert len(topics) == 4
    assert len(calls) == 10 and "/items/r5" not in calls
    assert calls.count("/items/r3") == calls.count("/items/r4") == 2
    assert len(photos) == len(set(photos)) == 8
    clear_workers()

    async def miss(*args):
        return b""

    monkeypatch.setattr(rec, "read_preview", miss)
    for index, topic in enumerate(topics, 1):
        ctx = client.get("/api/v1/studio/context", params={"topic_id": topic["id"]}).json()["data"]
        preview = ctx["timeline_preview"]
        assert preview["story"]["title"] == f"事件{index}"
        if index == 4:
            assert "briefs" not in preview
            continue
        detail = preview["briefs"][f"r{index}"]
        assert detail["summary"] == "报道摘要"
        images = detail["images"]
        assert images[0]["thumbnail"].startswith("data:image/webp;base64,")
        assert images[6]["thumbnail"].startswith("/api/v1/sources/previews/")
        assert images[7]["thumbnail"].startswith("https://aihot.news/api/img-proxy?")
        assert images[0]["url"] == "https://cdn.example.org/0.png"
        thumb = client.get(images[6]["thumbnail"])
        assert thumb.headers["content-type"] == "image/webp"
        assert Image.open(BytesIO(thumb.content)).size == (480, 320)
        assert client.get(f"/api/v1/sources/reports/r{index}").json()["data"] == detail
        mid = preview["material_id"]
        counts = client.get(f"/api/v1/studio/events/{mid}/image-candidates").json()["data"]
        assert counts["image_count"] == 7 and counts["skipped_images"] == 1
    assert len(calls) == 10
    # Re-sync via the source endpoint even if the ranking consists entirely of duplicates.
    assert client.post(f"/api/v1/sources/{source_id}/fetch").is_success
    assert len(photos) == 9 and photos[-1].endswith("7.png")
    clear_workers()


def test_daily_cleanup_expires_only_old_preview_entries(client):
    now = utcnow()
    with contextmanager(app.dependency_overrides[get_db])() as db:
        for prefix in ("aihot:thumb:", "aihot:brief:", "aihot:timeline:"):
            db.add(RuntimeKV(key=prefix + "old", value={}, updated_at=now - timedelta(hours=25)))
            db.add(RuntimeKV(key=prefix + "fresh", value={}, updated_at=now - timedelta(hours=2)))
        db.add(RuntimeKV(key="aihot:stories:old", value={}, updated_at=now - timedelta(days=2)))
        db.commit()
        clean_materials(db, now)
        for prefix in ("aihot:thumb:", "aihot:brief:", "aihot:timeline:"):
            assert db.get(RuntimeKV, prefix + "old") is None
            assert db.get(RuntimeKV, prefix + "fresh") is not None
        assert db.get(RuntimeKV, "aihot:stories:old") is not None
