import json
import sqlite3
import time
from collections import defaultdict, deque
from collections.abc import Callable, Iterator
from functools import lru_cache
from pathlib import PurePath
from threading import Lock

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.ingest.extract import IngestionError, validate_file
from app.ingest.service import delete_document, ingest_document
from app.llm.gemini import GeminiModel
from app.llm.insights import (
    InvalidModelResponse,
    ModelRateLimitError,
    SummaryKind,
    analyze_sentiment,
    summarize,
)
from app.llm.intent import Intent, MiniLMIntentClassifier
from app.llm.service import AnswerService
from app.progress import select_file, step, stream_events
from app.retrieval.embedder import FastEmbedder
from app.retrieval.index import SessionIndexStore
from app.storage.db import connect, initialize_database

router = APIRouter(prefix="/api")
MAX_FILE_SIZE = 10 * 1024 * 1024
MAX_DOCUMENTS = 5
MAX_QUESTION_LENGTH = 4000
CHAT_LIMIT = 20
CHAT_WINDOW = 60
_chat_requests: dict[str, deque[float]] = defaultdict(deque)
_chat_lock = Lock()


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)


class SummaryRequest(BaseModel):
    kind: SummaryKind = "short"


@lru_cache(maxsize=1)
def get_embedder() -> FastEmbedder:
    return FastEmbedder()


@lru_cache(maxsize=1)
def get_intent_classifier() -> Callable[[str], Intent]:
    return MiniLMIntentClassifier(get_embedder()).classify


@lru_cache(maxsize=1)
def get_indexes() -> SessionIndexStore:
    return SessionIndexStore(settings.data_dir / "faiss")


def get_model_builder() -> Callable[[str], GeminiModel]:
    return lambda name: GeminiModel(name, settings.gemini_api_key)


def get_db() -> Iterator[sqlite3.Connection]:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    connection = connect(settings.data_dir / "intelliassist.sqlite3")
    initialize_database(connection)
    try:
        yield connection
    finally:
        connection.close()


def _allow_chat(session_id: str) -> bool:
    now = time.monotonic()
    with _chat_lock:
        requests = _chat_requests[session_id]
        while requests and requests[0] <= now - CHAT_WINDOW:
            requests.popleft()
        if len(requests) >= CHAT_LIMIT:
            return False
        requests.append(now)
        return True


def _session_documents(
    connection: sqlite3.Connection, session_id: str
) -> list[tuple[int, str]]:
    return connection.execute(
        "SELECT id, filename FROM documents WHERE session_id = ? ORDER BY id",
        (session_id,),
    ).fetchall()


def _owned_document(
    connection: sqlite3.Connection, session_id: str, document_id: int
) -> tuple[str, list[tuple[int, str]]] | None:
    document = connection.execute(
        "SELECT filename FROM documents WHERE id = ? AND session_id = ?",
        (document_id, session_id),
    ).fetchone()
    if document is None:
        return None
    pages = connection.execute(
        "SELECT page_number, page_text FROM pages WHERE document_id = ? "
        "ORDER BY page_number",
        (document_id,),
    ).fetchall()
    return document[0], pages


@router.post("/documents")
def upload_documents(
    request: Request,
    files: list[UploadFile] = File(...),
    connection: sqlite3.Connection = Depends(get_db),
    embedder: FastEmbedder = Depends(get_embedder),
    indexes: SessionIndexStore = Depends(get_indexes),
) -> StreamingResponse:
    session_id = request.state.session_id
    if len(files) > MAX_DOCUMENTS:
        raise HTTPException(413, "Upload at most 5 files at a time.")

    def process(emit: Callable) -> None:
        outcomes = []
        for i, file in enumerate(files):
            emit(
                "upload",
                dict(
                    index=i,
                    filename=file.filename or "upload",
                    step="validation",
                    label="Validate file",
                    state="pending",
                    details={},
                ),
            )
        with indexes.lock_for(session_id):
            count = len(_session_documents(connection, session_id))
            for i, file in enumerate(files):
                filename = file.filename or "upload"
                select_file(i, filename)
                try:
                    with step("validation", "Validate file") as info:
                        if count >= MAX_DOCUMENTS:
                            raise IngestionError(
                                "A session can contain at most 5 documents."
                            )
                        content = file.file.read(MAX_FILE_SIZE + 1)
                        if len(content) > MAX_FILE_SIZE:
                            raise IngestionError("File must be 10 MB or smaller.")
                        validate_file(filename, content)
                        info["bytes"] = len(content)
                    document_id = ingest_document(
                        connection, filename, content, session_id, embedder, indexes
                    )
                except Exception as exc:
                    reason = (
                        str(exc)
                        if isinstance(exc, IngestionError)
                        else "Processing failed. Please retry."
                    )
                    outcomes.append(
                        dict(filename=filename, status="failed", reason=reason)
                    )
                    continue
                count += 1
                outcomes.append(dict(filename=filename, status="ready", id=document_id))
                emit(
                    "upload",
                    dict(
                        index=i,
                        filename=filename,
                        step="ready",
                        label="Ready",
                        state="done",
                        details=dict(document_id=document_id),
                    ),
                )
        emit("final", dict(documents=outcomes))

    return stream_events(process)


@router.get("/documents")
def list_documents(
    request: Request, connection: sqlite3.Connection = Depends(get_db)
) -> dict[str, list[dict[str, object]]]:
    return {
        "documents": [
            {"id": document_id, "filename": filename, "status": "ready"}
            for document_id, filename in _session_documents(
                connection, request.state.session_id
            )
        ]
    }


@router.get("/documents/{document_id}/content")
def document_content(
    document_id: int,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    owned = _owned_document(connection, request.state.session_id, document_id)
    if owned is None:
        raise HTTPException(404, "Document not found.")
    filename, pages = owned
    chunks = connection.execute(
        "SELECT page_number, start_offset, end_offset FROM chunks "
        "WHERE document_id = ? ORDER BY page_number, start_offset",
        (document_id,),
    ).fetchall()
    pdf = PurePath(filename).suffix.lower() == ".pdf"
    return {
        "id": document_id,
        "filename": filename,
        "pages": [
            {
                **({"page_number": number} if pdf else {}),
                "text": text,
                "chunks": [
                    {"start_offset": start, "end_offset": end}
                    for page, start, end in chunks
                    if page == number
                ],
            }
            for number, text in pages
        ],
    }


@router.delete("/documents/{document_id}", status_code=204)
def remove_document(
    document_id: int,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
    indexes: SessionIndexStore = Depends(get_indexes),
) -> None:
    if not delete_document(connection, document_id, request.state.session_id, indexes):
        raise HTTPException(404, "Document not found.")


@router.get("/history")
def read_history(
    request: Request, connection: sqlite3.Connection = Depends(get_db)
) -> dict[str, list[dict[str, object]]]:
    rows = connection.execute(
        "SELECT role, content, sources FROM messages WHERE session_id = ? ORDER BY id",
        (request.state.session_id,),
    ).fetchall()
    messages = []
    for role, content, raw_sources in rows:
        sources = json.loads(raw_sources)
        for source in sources:
            exists = connection.execute(
                "SELECT 1 FROM documents WHERE id = ? AND session_id = ?",
                (source.get("document_id"), request.state.session_id),
            ).fetchone()
            source["available"] = exists is not None
        messages.append({"role": role, "content": content, "sources": sources})
    return {"messages": messages}


@router.delete("/history", status_code=204)
def clear_history(
    request: Request, connection: sqlite3.Connection = Depends(get_db)
) -> None:
    connection.execute(
        "DELETE FROM messages WHERE session_id = ?", (request.state.session_id,)
    )
    connection.commit()


@router.post("/documents/{document_id}/summary")
def summarize_document(
    document_id: int,
    body: SummaryRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
    build_model: Callable[[str], GeminiModel] = Depends(get_model_builder),
) -> dict[str, object]:
    if not _allow_chat(request.state.session_id):
        raise HTTPException(429, "Request rate limit reached. Try again shortly.")
    owned = _owned_document(connection, request.state.session_id, document_id)
    if owned is None:
        raise HTTPException(404, "Document not found.")
    filename, pages = owned
    try:
        result = summarize(
            connection,
            document_id,
            "\n\n".join(text for _, text in pages),
            body.kind,
            build_model,
        )
    except ModelRateLimitError as error:
        raise HTTPException(429, str(error)) from error
    return {
        "document_id": document_id,
        "filename": filename,
        "kind": body.kind,
        "summary": result,
    }


@router.post("/documents/{document_id}/sentiment")
def document_sentiment(
    document_id: int,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
    build_model: Callable[[str], GeminiModel] = Depends(get_model_builder),
) -> dict[str, object]:
    owned = _owned_document(connection, request.state.session_id, document_id)
    if owned is None:
        raise HTTPException(404, "Document not found.")
    filename, pages = owned
    if not _allow_chat(request.state.session_id):
        raise HTTPException(429, "Request rate limit reached. Try again shortly.")
    try:
        result, partial = analyze_sentiment(
            connection, document_id, "\n\n".join(page for _, page in pages), build_model
        )
    except ModelRateLimitError as error:
        raise HTTPException(429, str(error)) from error
    except InvalidModelResponse as error:
        raise HTTPException(502, str(error)) from error
    response = {"document_id": document_id, "filename": filename, **result.model_dump()}
    if partial:
        response["notice"] = (
            "Only part of the document was analyzed because it exceeded "
            "the analysis limit."
        )
    return response


@router.post("/chat")
def chat(
    body: ChatRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
    embedder: FastEmbedder = Depends(get_embedder),
    indexes: SessionIndexStore = Depends(get_indexes),
    classify_intent: Callable[[str], Intent] = Depends(get_intent_classifier),
    build_model: Callable[[str], GeminiModel] = Depends(get_model_builder),
) -> StreamingResponse:
    session_id = request.state.session_id
    question = body.question.strip()
    if not question:
        raise HTTPException(422, "Question cannot be blank.")
    if not _allow_chat(session_id):
        raise HTTPException(429, "Chat rate limit reached. Try again shortly.")

    def process(emit: Callable) -> None:
        try:
            service = AnswerService(
                connection, embedder, indexes, classify_intent, build_model
            )
            for event in service.stream(session_id, question):
                if event.event == "final":
                    emit(
                        "final",
                        dict(
                            text=event.text,
                            sources=event.sources,
                            retrieval=event.retrieval,
                            model=event.model,
                        ),
                    )
                else:
                    emit(event.event, dict(text=event.text))
        except ModelRateLimitError as error:
            emit("error", dict(message=str(error)))
        except Exception:
            emit(
                "error",
                dict(message="The request could not be completed. Please retry."),
            )

    return stream_events(process)
