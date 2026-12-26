import sqlite3
from collections.abc import Callable

from app.llm.gemini import GeminiModel
from app.llm.insights import summarize
from app.llm.sources import public_sources
from app.storage.db import save_exchange


def answer_overview(
    connection: sqlite3.Connection,
    session_id: str,
    question: str,
    build_model: Callable[[str], GeminiModel],
) -> tuple[str, tuple[dict[str, object], ...]]:
    documents = connection.execute(
        "SELECT id, filename FROM documents WHERE session_id = ? ORDER BY id",
        (session_id,),
    ).fetchall()
    summaries = []
    sources = []
    for document_id, filename in documents:
        pages = connection.execute(
            "SELECT page_text FROM pages WHERE document_id = ? ORDER BY page_number",
            (document_id,),
        ).fetchall()
        summary = summarize(
            connection,
            document_id,
            "\n\n".join(page for (page,) in pages),
            "short",
            build_model,
        )
        summaries.append(f"{filename}: {summary}")
        sources.append({"document_id": document_id})
    answer = "\n\n".join(summaries) or "I couldn't find that in your documents."
    public = public_sources(connection, session_id, tuple(sources))
    save_exchange(connection, session_id, question, answer, public)
    return answer, public
