from collections.abc import Callable

from psycopg import Connection

from app.llm.gemini import GeminiModel
from app.llm.insights import summarize
from app.llm.sources import public_sources
from app.storage.db import save_exchange


def answer_overview(
    connection: Connection,
    user_id: str,
    question: str,
    build_model: Callable[[str], GeminiModel],
) -> tuple[str, tuple[dict[str, object], ...]]:
    documents = connection.execute(
        "SELECT id, filename FROM documents WHERE user_id = %s ORDER BY id",
        (user_id,),
    ).fetchall()
    summaries = []
    sources = []
    for document_id, filename in documents:
        pages = connection.execute(
            "SELECT page_text FROM pages WHERE document_id = %s AND user_id=%s ORDER "
            "BY page_number",
            (document_id, user_id),
        ).fetchall()
        summary = summarize(
            connection,
            user_id,
            document_id,
            "\n\n".join(page for (page,) in pages),
            "short",
            build_model,
        )
        summaries.append(f"{filename}: {summary}")
        sources.append({"document_id": document_id})
    answer = "\n\n".join(summaries) or "I couldn't find that in your documents."
    public = public_sources(connection, user_id, tuple(sources))
    save_exchange(connection, user_id, question, answer, public)
    return answer, public
