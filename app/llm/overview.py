from collections.abc import Callable

from psycopg import Connection

from app.llm.gemini import GeminiModel
from app.llm.insights import summarize


def answer_overview(
    connection: Connection,
    user_id: str,
    build_model: Callable[[str], GeminiModel],
) -> tuple[str, tuple[dict[str, object], ...]]:
    documents = connection.execute(
        """SELECT d.id, d.filename,
                  string_agg(p.page_text, E'\\n\\n' ORDER BY p.page_number)
           FROM documents d JOIN pages p ON p.document_id=d.id AND p.user_id=d.user_id
           WHERE d.user_id=%s GROUP BY d.user_id,d.id ORDER BY d.id""",
        (user_id,),
    ).fetchall()
    summaries = []
    sources = []
    for document_id, filename, text in documents:
        summary = summarize(
            connection,
            user_id,
            document_id,
            text,
            "short",
            build_model,
        )
        summaries.append(f"{filename}: {summary}")
        sources.append({"document_id": document_id, "filename": filename})
    answer = "\n\n".join(summaries) or "I couldn't find that in your documents."
    return answer, tuple(sources)
