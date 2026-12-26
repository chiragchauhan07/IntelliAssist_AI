from fastapi.testclient import TestClient

from app.main import app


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
    assert "--ink: #111" in styles.text
    assert "#FFE36E" not in styles.text
    assert client.get("/web/orbs.js").status_code == 200
    assert 'href="#/documents"' in page.text
    assert "innerHTML" not in script.text
