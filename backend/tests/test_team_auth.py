import html
import re
from contextlib import contextmanager
from datetime import timedelta

from pydantic import SecretStr
from sqlalchemy import select

from app.core import team_auth
from app.core.config import settings
from app.core.database import get_db
from app.core.models import Article, ArticleImage, RuntimeKV, utcnow
from app.main import app

AUTH = "/api/v1/auth"
PASSWORD = "shared password for tests"
ACCOUNT = {"username": "TeamEditor", "password": PASSWORD}


def test_session_login_and_revocation(client, monkeypatch):
    client.cookies.clear()
    assert client.get("/api/v1/live").is_success
    assert not client.get(AUTH + "/session").json()["data"]["authenticated"]
    for path in ("/articles", "/topics", "/settings/models", "/templates", "/studio/context",
                 "/sources/health-summary", "/studio/articles/1/images/img_1", "/health"):
        assert client.get("/api/v1" + path).status_code == 401
    assert client.post("/api/v1/studio/generate", json={}).status_code == 401
    assert client.post("/api/v1/settings/models/image/test", json={}).status_code == 401
    assert client.post("/api/v1/sources/cron/fetch-due").status_code == 401
    login = AUTH + "/login"
    response = client.post(login, json={**ACCOUNT, "password": "bad-password"})
    assert response.status_code == 401 and "bad-password" not in response.text
    assert client.post(login, json=ACCOUNT, headers={"Origin": "https://other.test"}).status_code == 403
    response = client.post(login, json=ACCOUNT)
    assert response.is_success and PASSWORD not in response.text
    assert "HttpOnly" in response.headers["set-cookie"] and "SameSite=strict" in response.headers["set-cookie"]
    assert client.get(AUTH + "/session").json()["data"]["authenticated"]
    assert client.get("/api/v1/articles").is_success
    saved = client.cookies.get(team_auth.COOKIE)
    assert client.post(AUTH + "/logout").is_success
    client.cookies.set(team_auth.COOKIE, saved)
    assert client.get("/api/v1/articles").status_code == 401
    monkeypatch.setattr(settings, "TEAM_PASSWORD_HASH", SecretStr(""))
    assert client.post(login, json=ACCOUNT).status_code == 503
    assert client.get("/api/v1/articles").status_code == 401


def test_account_required_case_sensitive_and_renaming_revokes_sessions(client, monkeypatch):
    login = AUTH + "/login"
    client.cookies.clear()
    assert client.post(login, json={"password": PASSWORD}).status_code == 400
    assert client.post(login, json={**ACCOUNT, "username": " "}).status_code == 400
    mismatch = client.post(login, json={**ACCOUNT, "username": "teameditor"})
    wrong = client.post(login, json={**ACCOUNT, "password": "wrong"})
    assert mismatch.status_code == wrong.status_code == 401 and mismatch.json() == wrong.json()
    assert not client.get(AUTH + "/session").json()["data"]["authenticated"]
    assert client.post(login, json=ACCOUNT).is_success
    monkeypatch.setattr(settings, "TEAM_USERNAME", "NewEditor")
    assert client.get("/api/v1/articles").status_code == 401
    monkeypatch.setattr(settings, "TEAM_USERNAME", "")
    assert not client.get(AUTH + "/session").json()["data"]["configured"]
    assert client.post(login, json=ACCOUNT).status_code == 503


def test_expiry_password_rotation_and_throttling(client, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(team_auth, "utcnow", lambda: utcnow() + timedelta(days=8))
        assert client.get("/api/v1/articles").status_code == 401
    with monkeypatch.context() as patch:
        patch.setattr(settings, "TEAM_PASSWORD_HASH", SecretStr(team_auth.password_hash("new")))
        assert client.get("/api/v1/articles").status_code == 401
    assert client.get("/api/v1/articles").is_success
    client.cookies.clear()
    for _ in range(8):
        assert client.post(AUTH + "/login", json={**ACCOUNT, "username": "wrong"}).status_code == 401
    assert client.post(AUTH + "/login", json=ACCOUNT).status_code == 429
    monkeypatch.setattr(team_auth, "utcnow", lambda: utcnow() + timedelta(minutes=11))
    assert client.post(AUTH + "/login", json=ACCOUNT).is_success
    with contextmanager(app.dependency_overrides[get_db])() as db:
        assert not db.scalar(select(RuntimeKV.key).where(RuntimeKV.key.startswith("team:attempt:")))


def test_wechat_link_only_grants_one_file_for_one_hour(client, monkeypatch):
    path = "/api/v1/studio/articles/987"
    file = path + "/assets/" + "a" * 64
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.add(Article(id=987, title="test", content_markdown=f"![a](https://testserver{file})"))
        db.flush()
        db.add(ArticleImage(article_id=987, key="a" * 64, data=b"image", mime="image/png"))
        db.commit()
    content = client.post(path + "/export-wechat").json()["data"]["html"]
    url = html.unescape(re.search(r'<img src="([^"]+)"', content)[1])
    client.cookies.clear()
    assert client.get(file).status_code == 401
    assert client.get(url).content == b"image"
    assert client.get(url.replace("987", "988", 1)).status_code == 401
    assert client.get("/api/v1/articles?" + url.split("?")[1]).status_code == 401
    expiry = int(url.split("expires=")[1].split("&")[0])
    monkeypatch.setattr(team_auth.time, "time", lambda: expiry + 1)
    assert client.get(url).status_code == 401
