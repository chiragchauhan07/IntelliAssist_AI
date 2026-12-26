import sqlite3
from pathlib import PurePath


def public_sources(
    connection: sqlite3.Connection,
    session_id: str,
    sources: tuple[dict[str, object], ...],
) -> tuple[dict[str, object], ...]:
    public = []
    for source in sources:
        row = connection.execute(
            "SELECT filename FROM documents WHERE id = ? AND session_id = ?",
            (source["document_id"], session_id),
        ).fetchone()
        if row is None:
            continue
        result = {**source, "filename": row[0]}
        if PurePath(row[0]).suffix.lower() != ".pdf":
            result.pop("page_number", None)
        public.append(result)
    return tuple(public)
