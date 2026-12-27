from unittest.mock import Mock

from fastapi.testclient import TestClient

from app.main import app


def test_startup_preloads_embeddings_and_reuses_gemini(monkeypatch):
    from app.api import get_model_builder, model_client

    loads = []
    monkeypatch.setattr("app.main.get_embedder", lambda: loads.append("loaded"))
    monkeypatch.setattr("app.api.GeminiModel", lambda name, key: object())
    with TestClient(app):
        assert loads == ["loaded"]
        db = Mock()
        db.execute.return_value.fetchone.return_value = None
        build = get_model_builder(Mock(), db)
        assert build("first") is get_model_builder(Mock(), db)("first")
        assert build("first") is not build("second")
    model_client.cache_clear()


def test_health_returns_ok() -> None:
    response = TestClient(app).get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_frontend_and_static_assets_are_served() -> None:
    client = TestClient(app)

    page = client.get("/")
    styles = client.get("/web/styles.css")
    script = client.get("/web/app.js")

    assert page.status_code == styles.status_code == script.status_code == 200
    assert 'id="file-input"' in page.text
    assert 'id="upload-guide"' in page.text
    assert 'id="file-count"' in page.text
    assert 'href="#/chat">Start asking' in page.text
    assert 'class="skeleton" role="status"' in page.text
    assert "prefers-reduced-motion: no-preference" in styles.text
    assert "skeleton(pages)" in script.text and "skeleton(messages)" in script.text
    assert "--ink: #111" in styles.text
    evidence = styles.text.split("#pages mark {")[1].split("}")[0]
    assert "background: #FFE36E" in evidence and "color: #111111" in evidence
    assert "border" not in evidence
    assert styles.text.upper().count("#FFE36E") == 1
    assert client.get("/web/orbs.js").status_code == 200
    assert 'href="#/documents"' in page.text
    assert "innerHTML" not in script.text


def test_account_navigation_and_avatars():
    client = TestClient(app)
    page = client.get("/").text
    assert 'class="signed-out"' in page
    assert '<form id="auth">' in page
    assert 'aria-label="Loading" hidden' in page
    assert 'id="submit-auth" disabled' in page
    assert 'name="password" type="password"' in page
    assert 'id="eye" type="button" aria-label="Show password"' in page
    for route in ("signup", "chat", "documents", "settings"):
        assert f'href="#/{route}"' in page
    assert 'id="new-chat" href="#/chat"' in page
    assert 'id="chat-list"' in page
    assert "Delete all chats" in page
    for number in range(1, 16):
        image = client.get(f"/web/avatars/avatar-{number:02}.webp")
        assert image.headers["content-type"] == "image/webp"
        assert image.content[8:12] == b"WEBP"
