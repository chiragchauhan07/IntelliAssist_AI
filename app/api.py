import time
from collections import defaultdict, deque
from collections.abc import Callable, Iterator
from functools import lru_cache
from pathlib import PurePath
from threading import Lock
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from psycopg import Connection
from pydantic import BaseModel, Field

from app.config import settings
from app.ingest.archive import MAX_FILE_SIZE, expand
from app.ingest.extract import NUMBERED, IngestionError, validate_file
from app.ingest.service import MAX_DOCUMENTS, delete_document, ingest_document
from app.llm.gemini import GeminiModel
from app.llm.insights import (
    InvalidModelResponse,
    ModelRateLimitError,
    SummaryKind,
    analyze_sentiment,
    summarize,
)
from app.llm.service import AnswerService
from app.progress import select_file, step, stream_events
from app.retrieval.embedder import FastEmbedder
from app.storage.db import (
    conversation_exists,
    list_conversations,
)

router = APIRouter(prefix="/api")
MAX_QUESTION_LENGTH = 4000
CHAT_LIMIT = 20
CHAT_WINDOW = 60
_chat_requests: dict[str, deque[float]] = defaultdict(deque)
_chat_lock = Lock()
_upload_lock = Lock()


class ChatRequest(BaseModel):
    conversation_id: UUID | None = None
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)


class SummaryRequest(BaseModel):
    kind: SummaryKind = "short"


@lru_cache(maxsize=1)
def get_embedder() -> FastEmbedder:
    return FastEmbedder()


@lru_cache
def model_client(name: str) -> GeminiModel:
    return GeminiModel(name, settings.gemini_api_key)


def get_model_builder() -> Callable[[str], GeminiModel]:
    return model_client


def get_db(request: Request) -> Iterator[Connection]:
    with request.app.state.pool.connection() as connection:
        yield connection


def _allow_chat(user_id: str) -> bool:
    now = time.monotonic()
    with _chat_lock:
        requests = _chat_requests[user_id]
        while requests and requests[0] <= now - CHAT_WINDOW:
            requests.popleft()
        if len(requests) >= CHAT_LIMIT:
            return False
        requests.append(now)
        return True


def _user_documents(connection: Connection, user_id: str) -> list[tuple[int, str]]:
    return connection.execute(
        "SELECT id, filename FROM documents WHERE user_id = %s ORDER BY id",
        (user_id,),
    ).fetchall()


def _owned_document(
    connection: Connection, user_id: str, document_id: int
) -> tuple[str, list[tuple[int, str]]] | None:
    document = connection.execute(
        "SELECT filename FROM documents WHERE id = %s AND user_id = %s",
        (document_id, user_id),
    ).fetchone()
    if document is None:
        return None
    pages = connection.execute(
        "SELECT page_number, page_text FROM pages WHERE document_id = %s AND "
        "user_id = %s "
        "ORDER BY page_number",
        (document_id, user_id),
    ).fetchall()
    return document[0], pages


@router.post("/documents")
def upload_documents(
    request: Request,
    files: list[UploadFile] = File(...),
    connection: Connection = Depends(get_db),
    embedder: FastEmbedder = Depends(get_embedder),
) -> StreamingResponse:
    user_id = request.state.user_id
    if len(files) > MAX_DOCUMENTS:
        raise HTTPException(413, "Upload at most 5 files at a time.")

    def _process(emit: Callable) -> None:
        outcomes = []
        entries = (
            entry
            for file in files
            for entry in expand(
                file.filename or "upload", file.file.read(MAX_FILE_SIZE + 1)
            )
        )
        for i, (filename, content) in enumerate(entries):
            emit(
                "upload",
                dict(
                    index=i,
                    filename=filename,
                    step="validation",
                    label="Validate file",
                    state="pending",
                    details={},
                ),
            )
            select_file(i, filename)
            try:
                with step("validation", "Validate file") as info:
                    if len(_user_documents(connection, user_id)) >= MAX_DOCUMENTS:
                        raise IngestionError(
                            "An account can contain at most 5 documents."
                        )
                    if isinstance(content, str):
                        raise IngestionError(content)
                    validate_file(filename, content)
                    info["bytes"] = len(content)
                document_id = ingest_document(
                    connection, filename, content, user_id, embedder
                )
            except Exception as exc:
                reason = (
                    str(exc)
                    if isinstance(exc, IngestionError)
                    else "Processing failed. Please retry."
                )
                outcomes.append(dict(filename=filename, status="failed", reason=reason))
                continue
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

    def process(emit: Callable) -> None:
        with _upload_lock:
            _process(emit)

    return stream_events(process)


@router.get("/documents")
def list_documents(
    request: Request, connection: Connection = Depends(get_db)
) -> dict[str, list[dict[str, object]]]:
    return {
        "documents": [
            {"id": document_id, "filename": filename, "status": "ready"}
            for document_id, filename in _user_documents(
                connection, request.state.user_id
            )
        ]
    }


@router.get("/documents/{document_id}/content")
def document_content(
    document_id: int,
    request: Request,
    connection: Connection = Depends(get_db),
) -> dict[str, object]:
    owned = _owned_document(connection, request.state.user_id, document_id)
    if owned is None:
        raise HTTPException(404, "Document not found.")
    filename, pages = owned
    chunks = connection.execute(
        "SELECT page_number, start_offset, end_offset FROM chunks "
        "WHERE document_id = %s AND user_id = %s ORDER BY page_number, start_offset",
        (document_id, request.state.user_id),
    ).fetchall()
    numbered = PurePath(filename).suffix.lower() in NUMBERED
    return {
        "id": document_id,
        "filename": filename,
        "pages": [
            {
                **({"page_number": number} if numbered else {}),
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
    connection: Connection = Depends(get_db),
) -> None:
    if not delete_document(connection, document_id, request.state.user_id):
        raise HTTPException(404, "Document not found.")


@router.get("/conversations")
def conversations(request: Request, connection: Connection = Depends(get_db)):
    return {"conversations": list_conversations(connection, request.state.user_id)}


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(
    conversation_id: UUID, request: Request, connection: Connection = Depends(get_db)
):
    deleted = connection.execute(
        "DELETE FROM conversations WHERE user_id=%s AND id=%s",
        (request.state.user_id, conversation_id),
    )
    if not deleted.rowcount:
        raise HTTPException(404, "Chat not found.")


@router.get("/conversations/{conversation_id}/messages")
def read_history(
    conversation_id: UUID, request: Request, connection: Connection = Depends(get_db)
) -> dict[str, list[dict[str, object]]]:
    if not conversation_exists(connection, request.state.user_id, conversation_id):
        raise HTTPException(404, "Chat not found.")
    rows = connection.execute(
        "SELECT role, content, sources FROM messages "
        "WHERE user_id=%s AND conversation_id=%s ORDER BY id",
        (request.state.user_id, conversation_id),
    ).fetchall()
    owned = {doc for doc, _ in _user_documents(connection, request.state.user_id)}
    messages = []
    for role, content, sources in rows:
        for source in sources:
            source["available"] = source.get("document_id") in owned
        messages.append({"role": role, "content": content, "sources": sources})
    return {"messages": messages}


@router.delete("/conversations", status_code=204)
def clear_history(request: Request, connection: Connection = Depends(get_db)) -> None:
    connection.execute(
        "DELETE FROM conversations WHERE user_id = %s", (request.state.user_id,)
    )


@router.post("/documents/{document_id}/summary")
def summarize_document(
    document_id: int,
    body: SummaryRequest,
    request: Request,
    connection: Connection = Depends(get_db),
    build_model: Callable[[str], GeminiModel] = Depends(get_model_builder),
) -> dict[str, object]:
    if not _allow_chat(request.state.user_id):
        raise HTTPException(429, "Request rate limit reached. Try again shortly.")
    owned = _owned_document(connection, request.state.user_id, document_id)
    if owned is None:
        raise HTTPException(404, "Document not found.")
    filename, pages = owned
    try:
        result = summarize(
            connection,
            request.state.user_id,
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
    connection: Connection = Depends(get_db),
    build_model: Callable[[str], GeminiModel] = Depends(get_model_builder),
) -> dict[str, object]:
    owned = _owned_document(connection, request.state.user_id, document_id)
    if owned is None:
        raise HTTPException(404, "Document not found.")
    filename, pages = owned
    if not _allow_chat(request.state.user_id):
        raise HTTPException(429, "Request rate limit reached. Try again shortly.")
    try:
        result, partial = analyze_sentiment(
            connection,
            request.state.user_id,
            document_id,
            "\n\n".join(page for _, page in pages),
            build_model,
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
    connection: Connection = Depends(get_db),
    embedder: FastEmbedder = Depends(get_embedder),
    build_model: Callable[[str], GeminiModel] = Depends(get_model_builder),
) -> StreamingResponse:
    user_id = request.state.user_id
    question = body.question.strip()
    if not question:
        raise HTTPException(422, "Question cannot be blank.")
    if body.conversation_id and not conversation_exists(
        connection, user_id, body.conversation_id
    ):
        raise HTTPException(404, "Chat not found.")
    if not _allow_chat(user_id):
        raise HTTPException(429, "Chat rate limit reached. Try again shortly.")

    def process(emit: Callable) -> None:
        try:
            service = AnswerService(connection, embedder, build_model)
            for event in service.stream(user_id, question, body.conversation_id):
                if event.event == "final":
                    emit(
                        "final",
                        dict(
                            conversation_id=str(event.conversation_id),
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


@router.delete("/workspace", status_code=204)
def clear_workspace(request: Request, connection: Connection = Depends(get_db)) -> None:
    with connection.transaction():
        connection.execute(
            "DELETE FROM documents WHERE user_id=%s", (request.state.user_id,)
        )
        connection.execute(
            "DELETE FROM conversations WHERE user_id=%s", (request.state.user_id,)
        )
