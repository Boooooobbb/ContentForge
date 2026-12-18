from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.database import Base
from app.core.material_retention import MARKER, clean_materials
from app.core.models import Article, ArticleImage, FinalSnapshot, RuntimeKV
from app.modules.studio.article_assets import key


def test_daily_image_retention():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 17, 16, tzinfo=UTC)
    cutoff = now - timedelta(days=1)
    fresh = cutoff + timedelta(seconds=1)
    root = "https://example.org/api/v1/studio/articles/1/"
    urls = {name: root + "assets/" + key(name) for name in (
        "draft", "other", "variant", "final", "pending", "expired", "gallery", "staged",
    )}
    with Session(engine, autoflush=False) as db:
        db.add(Article(id=1, title="draft", content_markdown=f"![]({urls['draft']})"))
        db.add(Article(id=2, title="pasted", content_markdown=f'<img src="{urls["other"]}">'))
        db.flush()
        db.add(FinalSnapshot(article_id=1, generation=1, variant="a", title="published",
                             body=urls["final"], external=False, scope="test"))
        for name in urls:
            db.add(ArticleImage(article_id=1, key=key(name), mime="image/png", data=b"test"))
        db.add(RuntimeKV(key="studio_variants:1", updated_at=fresh, value={
            "items": [{"content_markdown": ""}, {"content_markdown": urls["variant"]},
                      {"content_markdown": f"![]({root}images/kept?size=large)"}],
            "pending_images": ["assets/" + key("pending")],
        }))
        db.add(RuntimeKV(key="image_hold:1:" + key("staged"), value={}, updated_at=fresh))
        db.add(RuntimeKV(key="studio_images:1", updated_at=fresh, value={"items": [
            {"image_url": root + "images/kept", "created_at": cutoff.isoformat()},
            {"image_url": root + "images/recent", "created_at": fresh.isoformat()},
            {"image_url": root + "images/expired", "created_at": cutoff.isoformat()},
            {"image_url": urls["gallery"], "created_at": fresh.isoformat()},
        ]}))
        for name in ("1:kept", "1:recent", "1:expired", "99:orphan"):
            db.add(RuntimeKV(key="ai_image:" + name, value={"data": "unused"},
                             updated_at=fresh if name == "1:recent" else cutoff))
        db.add(RuntimeKV(key="team:session:expired", value={}, updated_at=now - timedelta(days=8)))
        db.add(RuntimeKV(key=MARKER, value={"day": "2026-12-18", "deleted": 7}))
        db.commit()
        clean_materials(db, now)
        clean_materials(db, now + timedelta(seconds=2))
        assert db.get_one(RuntimeKV, MARKER).value == {
            "day": "2026-12-18", "deleted": 7, "images_deleted": 3,
        }
        assert not db.get(RuntimeKV, "team:session:expired")
        assert not db.get(RuntimeKV, "ai_image:99:orphan")
        assert not db.get(RuntimeKV, "ai_image:1:expired")
        assert db.get(RuntimeKV, "ai_image:1:recent")
        assert len(db.get_one(RuntimeKV, "studio_images:1").value["items"]) == 3
        assert set(db.scalars(select(ArticleImage.key))) == {key(k) for k in urls if k != "expired"}
        db.commit()
        clean_materials(db, now + timedelta(days=1))
        assert db.get_one(RuntimeKV, MARKER).value["images_deleted"] == 4
        assert db.get(RuntimeKV, "ai_image:1:kept")
        assert not db.get(RuntimeKV, "ai_image:1:recent")
        assert len(db.get_one(RuntimeKV, "studio_images:1").value["items"]) == 1
        assert set(db.scalars(select(ArticleImage.key))) == {
            key(k) for k in ("draft", "other", "variant", "final")
        }
