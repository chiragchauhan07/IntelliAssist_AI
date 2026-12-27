import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from uuid import uuid4

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.api import (
    _chat_requests,
    get_db,
    get_embedder,
    get_model_builder,
)
from app.auth import authenticate
from app.llm.sources import public_sources
from app.main import app

OWNER = "00000000-0000-0000-0000-000000000001"
OTHER = "00000000-0000-0000-0000-000000000002"


class FakeEmbedder:
    def embed(self, texts: list[str]):
        import numpy as np

        return np.tile(np.asarray([[1.0, 0.0, 0.0]], dtype=np.float32), (len(texts), 1))


class FakeModel:
    def __init__(self) -> None:
        self.stream_calls = 0
        self.invoke_calls = 0

    def invoke(self, prompt: str) -> str:
        self.invoke_calls += 1
        if "Return JSON" in prompt:
            return '{"sentiment":"neutral","tone":"matter-of-fact"}'
        return "A short summary of the document."

    def stream(self, prompt: str):
        self.stream_calls += 1
        yield "The document says this. [S1]"

    def structured(self, prompt: str, schema):
        self.invoke_calls += 1
        return schema(sentiment="neutral", tone="matter-of-fact")


@pytest.fixture
def api(database, connection, request):
    embedder = FakeEmbedder()
    model = FakeModel()
    closed = []

    def db_dependency():
        if getattr(request, "param", False):
            with database() as db:
                yield db
            closed.append(db.closed)
        else:
            yield connection

    _chat_requests.clear()

    def fake_auth(request: Request):
        request.state.user_id = request.headers.get("X-Test-User", OWNER)

    app.dependency_overrides[authenticate] = fake_auth
    app.dependency_overrides[get_db] = db_dependency
    app.dependency_overrides[get_embedder] = lambda: embedder
    app.dependency_overrides[get_model_builder] = lambda: lambda _: model
    with TestClient(app) as client:
        yield client, database, model, closed
    app.dependency_overrides.clear()


def upload(client: TestClient, filename: str, content: bytes):
    response = client.post(
        "/api/documents",
        files={"files": (filename, content, "text/plain")},
    )
    return response


def upload_result(response):
    name, data = upload_events(response)[-1]
    assert name == "final"
    return data


def upload_events(response):
    events = []
    for block in response.text.split("\n\n"):
        if block.startswith("event:"):
            name, data = block.split("\ndata: ", 1)
            events.append((name[7:], json.loads(data)))
    return events


def test_auth_required_and_public_config(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "supabase_publishable_key", "sb_publishable_example")
    with TestClient(app) as client:
        config = client.get("/api/config")
        assert config.json() == {
            "url": settings.supabase_url,
            "publishableKey": "sb_publishable_example",
        }
        assert "set-cookie" not in config.headers
        assert client.get("/api/documents").status_code == 401
        assert client.get("/api/gemini-key").status_code == 401
        assert client.post("/api/gemini-key/reveal").status_code == 401
        assert (
            client.get(
                "/api/conversations", headers={"Authorization": "Bearer invalid"}
            ).status_code
            == 401
        )


def test_documents_are_isolated_for_read_delete_and_summary(api) -> None:
    _, _, model, _ = api
    owner = TestClient(app)
    other = TestClient(app, headers={"X-Test-User": OTHER})
    try:
        document_id = upload_result(
            upload(owner, "private.txt", b"Private document content.")
        )["documents"][0]["id"]
        calls = model.invoke_calls

        assert other.get(f"/api/documents/{document_id}/content").status_code == 404
        assert other.delete(f"/api/documents/{document_id}").status_code == 404
        assert (
            other.post(
                f"/api/documents/{document_id}/summary", json={"kind": "short"}
            ).status_code
            == 404
        )
        assert other.get("/api/documents").json() == {"documents": []}
        assert model.invoke_calls == calls
    finally:
        owner.close()
        other.close()


def test_summary_and_sentiment_are_cached_per_document(api) -> None:
    client, _, model, _ = api
    document_id = upload_result(upload(client, "notes.txt", b"Some useful notes."))[
        "documents"
    ][0]["id"]

    first = client.post(f"/api/documents/{document_id}/summary", json={"kind": "short"})
    cid = first.json()["conversation_id"]
    query = "?conversation_id=" + cid
    again = client.post(
        f"/api/documents/{document_id}/summary" + query, json={"kind": "short"}
    )
    detailed = client.post(
        f"/api/documents/{document_id}/summary", json={"kind": "detailed"}
    )
    section_wise = client.post(
        f"/api/documents/{document_id}/summary", json={"kind": "section-wise"}
    )
    sentiment = client.post(f"/api/documents/{document_id}/sentiment" + query)
    messages = client.get(f"/api/conversations/{cid}/messages").json()["messages"]
    assert [m["content"] for m in messages] == [
        "Summarize notes.txt",
        first.json()["summary"],
        "Summarize notes.txt",
        again.json()["summary"],
        "What is the tone of notes.txt?",
        "neutral\nmatter-of-fact",
    ]
    assert all(m["sources"][0]["document_id"] == document_id for m in messages[1::2])
    client.post(f"/api/documents/{document_id}/sentiment")

    assert first.json()["summary"] == again.json()["summary"]
    assert detailed.json()["kind"] == "detailed"
    assert section_wise.json()["kind"] == "section-wise"
    assert sentiment.json()["tone"] == "matter-of-fact"
    assert model.invoke_calls == 4


def test_large_summary_uses_one_call_without_truncation(api) -> None:
    client, _, model, _ = api
    document_id = upload_result(
        upload(client, "long.txt", ("A section has useful facts. " * 500).encode())
    )["documents"][0]["id"]

    response = client.post(
        f"/api/documents/{document_id}/summary", json={"kind": "detailed"}
    )

    assert response.status_code == 200
    assert model.invoke_calls == 1
    assert "Only part of the document was analyzed" not in response.json()["summary"]


@pytest.mark.parametrize("api", [True], indirect=True)
def test_chat_sse_keeps_db_open_and_adds_filename_without_text_page(api) -> None:
    client, _, model, closed = api
    upload(client, "report.txt", b"The document says this.")

    response = client.post("/api/chat", json={"question": "What does it say?"})

    assert response.status_code == 200
    assert "event: token" in response.text
    final = response.text.split("event: final\ndata: ", 1)[1].split("\n\n", 1)[0]
    data = json.loads(final)
    assert data["sources"][0]["filename"] == "report.txt"
    assert "page_number" not in data["sources"][0]
    assert model.stream_calls == 1
    assert closed[-1]
    history = client.get(f"/api/conversations/{data['conversation_id']}/messages")
    assert [message["role"] for message in history.json()["messages"]] == [
        "user",
        "assistant",
    ]
    assert client.delete("/api/conversations").status_code == 204
    assert client.get("/api/conversations").json() == {"conversations": []}
    assert "page_number" not in history.json()["messages"][1]["sources"][0]


def test_overview_chat_summarizes_every_owned_document_without_retrieval(api) -> None:
    client, _, model, _ = api
    upload(client, "one.txt", b"First document.")
    upload(client, "two.txt", b"Second document.")

    response = client.post(
        "/api/chat", json={"question": "What is this document about?"}
    )
    final = response.text.split("event: final\ndata: ", 1)[1].split("\n\n", 1)[0]
    data = json.loads(final)

    assert "one.txt:" in data["text"]
    assert "two.txt:" in data["text"]
    assert set(data) == {"text", "sources", "conversation_id"}
    assert "semantic" not in [d.get("step") for _, d in upload_events(response)]
    assert model.invoke_calls == 2


def test_topic_summary_uses_normal_retrieval(api) -> None:
    client, _, model, _ = api
    upload(client, "refund.txt", b"Refunds require a receipt within 30 days." * 600)

    response = client.post(
        "/api/chat", json={"question": "Summarize the refund policy"}
    )
    final = response.text.split("event: final\ndata: ", 1)[1].split("\n\n", 1)[0]
    data = json.loads(final)

    assert set(data) == {"text", "sources", "conversation_id"}
    assert "semantic" in [d.get("step") for _, d in upload_events(response)]
    assert data["sources"][0]["filename"] == "refund.txt"
    assert model.stream_calls == 1


def test_upload_returns_each_file_result_and_rejects_large_batch_first(api) -> None:
    client, *_ = api
    mixed = client.post(
        "/api/documents",
        files=[
            ("files", ("good.txt", b"Some text.", "text/plain")),
            ("files", ("bad.doc", b"Not supported.", "application/msword")),
        ],
    )
    results = upload_result(mixed)["documents"]
    assert [item["status"] for item in results] == ["ready", "failed"]
    assert "reason" in results[1]

    too_many = client.post(
        "/api/documents",
        files=[("files", (f"{i}.txt", b"x", "text/plain")) for i in range(6)],
    )
    assert too_many.status_code == 413


def test_upload_stream_has_ordered_real_steps(api) -> None:
    client, *_ = api
    response = client.post(
        "/api/documents", files={"files": ("notes.txt", b"Some text.", "text/plain")}
    )
    events = upload_events(response)
    steps = [data for name, data in events if name == "upload"]

    assert steps.pop(0)["state"] == "pending"
    assert [step["step"] for step in steps] == [
        "validation",
        "validation",
        "extraction",
        "extraction",
        "cleaning",
        "cleaning",
        "chunking",
        "chunking",
        "embedding",
        "embedding",
        "indexing",
        "indexing",
        "ready",
    ]
    assert steps[3]["details"]["pages"] == 1
    assert steps[7]["details"]["chunks"] == 1
    assert steps[-1]["details"]["document_id"] == events[-1][1]["documents"][0]["id"]


def test_sentiment_invalid_reply_is_a_clear_client_error(api, monkeypatch) -> None:
    import app.api as routes

    client, *_ = api
    document_id = upload_result(upload(client, "notes.txt", b"Notes."))["documents"][0][
        "id"
    ]

    def invalid(*args, **kwargs):
        from app.llm.insights import InvalidModelResponse

        raise InvalidModelResponse("The sentiment response was invalid.")

    monkeypatch.setattr(routes, "analyze_sentiment", invalid)
    response = client.post(f"/api/documents/{document_id}/sentiment")
    assert response.status_code == 502
    assert response.json()["error"]["message"] == "The sentiment response was invalid."
    assert client.get("/api/conversations").json()["conversations"] == []


def test_summary_and_sentiment_share_request_limit(api, monkeypatch) -> None:
    import app.api as routes

    client, *_ = api
    monkeypatch.setattr(routes, "CHAT_LIMIT", 1)
    document_id = upload_result(upload(client, "notes.txt", b"Notes."))["documents"][0][
        "id"
    ]
    assert (
        client.post(
            f"/api/documents/{document_id}/summary", json={"kind": "short"}
        ).status_code
        == 200
    )
    limited = client.post(f"/api/documents/{document_id}/sentiment")
    assert limited.status_code == 429


def test_partial_sentiment_response_discloses_analysis_limit(api) -> None:
    client, *_ = api
    document_id = upload_result(
        upload(client, "large.txt", ("word " * 200_000).encode())
    )["documents"][0]["id"]

    response = client.post(f"/api/documents/{document_id}/sentiment")

    assert response.status_code == 200
    assert "Only part of the document was analyzed" in response.json()["notice"]


def test_history_keeps_sources_and_marks_deleted_document(api) -> None:
    client, *_ = api
    document_id = upload_result(
        upload(client, "source.txt", b"The document says this.")
    )["documents"][0]["id"]
    client.post("/api/chat", json={"question": "What does it say?"})
    cid = client.get("/api/conversations").json()["conversations"][0]["id"]
    url = f"/api/conversations/{cid}/messages"
    before = client.get(url).json()["messages"][1]["sources"]
    assert before[0]["filename"] == "source.txt"
    assert before[0]["available"] is True
    page = client.get(f"/api/documents/{document_id}/content").json()["pages"][0]
    assert set(page) == {"text"}
    source = before[0]
    assert source["document_id"] == document_id
    assert page["text"][source["start_offset"] : source["end_offset"]] == source["text"]
    assert "page_number" not in source

    client.delete(f"/api/documents/{document_id}")
    after = client.get(url).json()["messages"][1]["sources"]
    assert after[0]["available"] is False


def test_upload_limits_and_json_errors(api) -> None:
    client, *_ = api

    too_large = upload(client, "big.txt", b"x" * (10 * 1024 * 1024 + 1))
    assert too_large.status_code == 200
    assert upload_result(too_large)["documents"][0]["status"] == "failed"
    assert "10 MB" in upload_result(too_large)["documents"][0]["reason"]
    unsupported = upload(client, "notes.xls", b"hello")
    assert unsupported.status_code == 200
    assert upload_result(unsupported)["documents"][0]["status"] == "failed"
    assert "Unsupported" in upload_result(unsupported)["documents"][0]["reason"]
    assert "traceback" not in unsupported.text.lower()
    for number in range(5):
        assert upload(client, f"{number}.txt", b"A small note.").status_code == 200
    sixth = upload(client, "sixth.txt", b"Another note.")
    assert sixth.status_code == 200
    assert upload_result(sixth)["documents"][0]["status"] == "failed"
    assert "at most 5" in upload_result(sixth)["documents"][0]["reason"]
    assert "traceback" not in sixth.text.lower()


def test_chat_question_length_and_rate_limit(api, monkeypatch) -> None:
    import app.api as routes

    client, *_ = api
    monkeypatch.setattr(routes, "CHAT_LIMIT", 1)
    first = client.post("/api/chat", json={"question": "x" * 4001})
    assert first.status_code == 422
    upload(client, "notes.txt", b"A short note.")
    assert (
        client.post("/api/chat", json={"question": "What does it say?"}).status_code
        == 200
    )
    limited = client.post("/api/chat", json={"question": "What else?"})
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "http_429"


@pytest.mark.parametrize("api", [True], indirect=True)
def test_concurrent_uploads_save_both_embeddings(api) -> None:
    _, database, _, _ = api
    user_id = OWNER

    def concurrent_upload(filename: str):
        with TestClient(app) as client:
            response = client.post(
                "/api/documents",
                headers={"X-Test-User": user_id},
                files={"files": (filename, b"Orchid text in this file.", "text/plain")},
            )
            return response.status_code, upload_result(response)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(concurrent_upload, ["a.txt", "b.txt"]))

    assert [status for status, _ in results] == [200, 200]
    connection = database()
    rows = connection.execute(
        "SELECT document_id,embedding FROM chunks WHERE user_id=%s", (OWNER,)
    ).fetchall()
    assert len(rows) == 2 and rows[0][0] != rows[1][0]
    assert all(v for _, v in rows)
    connection.close()


def test_concurrent_upload_jobs_are_serialized(api, monkeypatch) -> None:
    import app.api as routes

    active = 0
    peak = 0
    guard = Lock()
    original = routes.ingest_document

    def tracked(*args, **kwargs):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        try:
            return original(*args, **kwargs)
        finally:
            with guard:
                active -= 1

    monkeypatch.setattr(routes, "ingest_document", tracked)

    def upload(filename: str):
        with TestClient(app) as client:
            return client.post(
                "/api/documents",
                headers={"X-Test-User": OWNER},
                files={"files": (filename, b"Orchid text.", "text/plain")},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(upload, ["serial-a.txt", "serial-b.txt"]))

    assert statuses == [200, 200]
    assert peak == 1


def test_saved_sources_keep_page_slide_and_sheet_numbers(connection) -> None:
    connection.cursor().executemany(
        "INSERT INTO documents (id, user_id, filename) OVERRIDING SYSTEM VALUE "
        "VALUES (%s, %s, %s)",
        [
            (1, OWNER, "notes.txt"),
            (2, OWNER, "paper.pdf"),
            (3, OWNER, "deck.pptx"),
            (4, OWNER, "data.xlsx"),
        ],
    )

    sources = public_sources(
        connection,
        OWNER,
        tuple(
            {"document_id": i, "page_number": i, "label": f"[S{i}]"}
            for i in range(1, 5)
        ),
    )

    assert "page_number" not in sources[0]
    assert [s["page_number"] for s in sources[1:]] == [2, 3, 4]


def test_chat_progress_and_fallback(api, monkeypatch) -> None:
    client, _, model, _ = api
    upload(client, "one.txt", b"Orchid watering.")
    upload(client, "two.txt", b"Garden birds.")

    def respond(prompt):
        if not model.stream_calls:
            model.stream_calls += 1
            raise TimeoutError("private detail")
        yield "Water [S1]"

    monkeypatch.setattr(model, "stream", respond)
    response = client.post("/api/chat", json={"question": "Orchid watering"})
    assert "private detail" not in response.text
    steps = [data for name, data in upload_events(response) if name == "step"]
    assert [s["step"] for s in steps if s["state"] == "active"] == [
        "intent",
        "keyword",
        "semantic",
        "fusion",
        "relevance",
        "generation",
        "generation",
        "citations",
    ]
    assert steps[3]["details"]["score"] == pytest.approx(1)
    assert steps[5]["details"]["score"] == 1
    assert steps[11]["state"] == "error"
    assert steps[12]["details"]["fallback"]
    assert steps[-1]["details"]["sources"] == 1
    assert all(s["duration_ms"] >= 0 for s in steps)


def test_failed_extraction_event(api) -> None:
    client, *_ = api
    events = upload_events(upload(client, "bad.pdf", b"broken"))
    failed = events[-2][1]
    assert failed["step"] == "extraction" and failed["state"] == "error"
    assert failed["details"]["reason"] == events[-1][1]["documents"][0]["reason"]


def test_verifies_signed_identity(monkeypatch):
    import time
    from types import SimpleNamespace

    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec

    from app.config import settings

    key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr(
        "app.auth.signing_keys",
        lambda issuer: SimpleNamespace(
            get_signing_key_from_jwt=lambda token: SimpleNamespace(key=key.public_key())
        ),
    )
    claims = dict(
        sub=str(uuid4()),
        aud="authenticated",
        iss=settings.supabase_url.rstrip("/") + "/auth/v1",
        exp=int(time.time()) + 600,
    )
    request = Request({"type": "http"})
    for change in [
        dict(exp=0),
        dict(iss="other"),
        dict(aud="other"),
        dict(sub="bad"),
        {},
        None,
    ]:
        signer = ec.generate_private_key(ec.SECP256R1()) if change == {} else key
        token = jwt.encode(claims | (change or {}), signer, algorithm="ES256")
        credentials = SimpleNamespace(credentials=token)
        if change is None:
            authenticate(request, credentials)
            assert request.state.user_id == claims["sub"]
        else:
            from fastapi import HTTPException

            with pytest.raises(HTTPException):
                authenticate(request, credentials)


def test_clear_actions_are_scoped_to_the_owner(api):
    client, *_ = api
    for account in (OWNER, OTHER):
        client.headers["X-Test-User"] = account
        upload(client, "note.txt", b"Orchid care requires water.")
        client.post("/api/chat", json={"question": "Orchid care?"})
        assert len(latest_messages(client)) == 2
    assert client.delete("/api/conversations").status_code == 204
    assert not client.get("/api/conversations").json()["conversations"]
    assert client.get("/api/documents").json()["documents"]
    client.post("/api/chat", json={"question": "Orchid care?"})
    assert client.delete("/api/workspace").status_code == 204
    assert not client.get("/api/documents").json()["documents"]
    assert not client.get("/api/conversations").json()["conversations"]
    client.headers["X-Test-User"] = OWNER
    assert client.get("/api/documents").json()["documents"]
    assert len(latest_messages(client)) == 2


def latest_messages(client):
    cid = client.get("/api/conversations").json()["conversations"][0]["id"]
    return client.get(f"/api/conversations/{cid}/messages").json()["messages"]


def test_conversation_ownership_and_activity(api):
    client, _, model, _ = api
    upload(client, "note.txt", b"Orchid watering instructions.")

    def ask(question, cid=None):
        response = client.post(
            "/api/chat", json={"question": question, "conversation_id": cid}
        )
        return upload_events(response)[-1][1]["conversation_id"]

    question = "Orchid watering? " * 8
    first = ask(question)
    second = ask("Orchid care?")
    assert first != second and model.invoke_calls == 0
    url = f"/api/conversations/{first}"
    client.headers["X-Test-User"] = OTHER
    assert client.get("/api/conversations").json() == {"conversations": []}
    assert client.get(url + "/messages").status_code == 404
    assert client.delete(url).status_code == 404
    doc = upload_result(upload(client, "own.txt", b"Private notes."))["documents"][0]
    for action in ("summary", "sentiment"):
        path = f"/api/documents/{doc['id']}/{action}?conversation_id={first}"
        assert client.post(path, json={}).status_code == 404
    assert model.invoke_calls == 0
    response = client.post(
        "/api/chat", json={"question": "hi", "conversation_id": first}
    )
    assert response.status_code == 404
    client.headers["X-Test-User"] = OWNER
    assert ask("When?", first) == first
    chats = client.get("/api/conversations").json()["conversations"]
    assert [c["id"] for c in chats] == [first, second]
    assert chats[0]["title"] == question[:80]
    assert chats[0]["question"] == question.strip()
    assert len(latest_messages(client)) == 4
    assert client.delete(url).status_code == 204
    assert client.get(url + "/messages").status_code == 404
    assert len(latest_messages(client)) == 2


def test_zip_quota_and_ocr_events(api, monkeypatch):
    from test_ingest import image_bytes, zipped

    client, *_ = api
    monkeypatch.setattr("pytesseract.image_to_string", lambda *a, **kw: "OCR content")
    upload(client, "first.txt", b"First")
    data = zipped({"a.png": image_bytes(), **{f"{i}.txt": b"Text" for i in range(4)}})
    response = upload(client, "files.zip", data)
    results = upload_result(response)["documents"]
    assert [d["status"] for d in results] == ["ready"] * 4 + ["failed"]
    assert "at most 5" in results[-1]["reason"]
    assert [
        d["filename"] for _, d in upload_events(response) if d.get("step") == "ocr"
    ] == ["a.png"] * 2
    saved = client.get(f"/api/documents/{results[0]['id']}/content").json()
    assert saved["pages"][0]["text"] == "OCR content"


def test_personal_keys_are_private(api, connection, monkeypatch):
    from unittest.mock import Mock

    from app.storage import keys

    client, _, model, _ = api
    app.dependency_overrides.pop(get_model_builder)
    monkeypatch.setattr(keys.settings, "key_encryption_secret", "12" * 32)
    google = Mock()
    google.getresponse.return_value.status = 200
    monkeypatch.setattr(keys, "HTTPSConnection", lambda *a, **kw: google)
    used = []

    def build(name, key):
        used.append(key)
        return model

    monkeypatch.setattr("app.api.GeminiModel", build)
    monkeypatch.setattr("app.api.model_client", lambda name: build(name, "shared"))
    url = "/api/gemini-key"
    other = {"X-Test-User": OTHER}
    assert client.put(url, json={"key": "mine", "user_id": OTHER}).status_code == 422
    assert client.put(url, json={"key": "mine"}).status_code == 204
    assert client.get(url).json() == {"configured": True}
    assert client.get(url, headers=other).json() == {"configured": False}
    reveal = url + "/reveal"
    assert client.post(reveal, headers=other).status_code == 404
    assert client.put(url, headers=other, json={"key": "theirs"}).status_code == 204
    assert client.put(url, json={"key": "replacement"}).status_code == 204
    response = client.post(reveal)
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"key": "replacement"}
    assert client.post(reveal, headers=other, json={"user_id": OWNER}).json() == {
        "key": "theirs"
    }
    ciphertext = connection.execute(
        "SELECT encrypted_key FROM gemini_keys WHERE user_id=%s", (OWNER,)
    ).fetchone()[0]
    assert b"replacement" not in ciphertext
    google.getresponse.return_value.status = 403
    rejected = client.put(url, json={"key": "rejected-secret"})
    assert rejected.status_code == 422 and "rejected-secret" not in rejected.text
    for headers in ({}, other):
        client.post(
            "/api/documents", headers=headers, files={"files": ("a.txt", b"Blue sky.")}
        )
        client.post(
            "/api/chat", headers=headers, json={"question": "What color is the sky?"}
        )
    assert used == ["replacement", "theirs"]
    assert client.delete(url, headers=other).status_code == 204
    assert client.post(reveal, headers=other).status_code == 404
    assert keys.load_key(connection, OWNER) == "replacement"
    client.post("/api/chat", headers=other, json={"question": "What color is the sky?"})
    assert used[-1] == "shared"
    connection.execute("INSERT INTO gemini_keys VALUES (%s,%s)", (OTHER, ciphertext))
    assert (
        client.post("/api/chat", headers=other, json={"question": "sky?"}).status_code
        == 503
    )


def test_quota_errors(api, monkeypatch):
    client, _, model, _ = api

    class Limited(Exception):
        code = 429

    def fail(*args):
        raise Limited("sensitive")

    for method in ("invoke", "structured", "stream"):
        monkeypatch.setattr(model, method, fail)
    doc = upload_result(upload(client, "a.txt", b"Blue sky."))["documents"][0]["id"]
    for action in ("summary", "sentiment"):
        response = client.post(f"/api/documents/{doc}/{action}", json={})
        assert response.status_code == 429
        assert response.json()["error"]["code"] == "gemini_quota"

    def ask():
        response = client.post("/api/chat", json={"question": "What color is the sky?"})
        assert "sensitive" not in response.text
        return upload_events(response)[-1][1]["code"]

    assert ask() == "gemini_quota"
    app.dependency_overrides.pop(get_model_builder)
    monkeypatch.setattr("app.api.keys.load_key", lambda db, user: "private")
    monkeypatch.setattr("app.api.GeminiModel", lambda name, key: model)
    assert ask() == "personal_quota"
    Limited.code = 403
    assert ask() == "personal_invalid"
    Limited.code = 503
    assert ask() == "gemini_error"
    response = client.post(f"/api/documents/{doc}/summary", json={})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "gemini_error"
    assert not client.get("/api/conversations").json()["conversations"]
