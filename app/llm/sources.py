from pathlib import PurePath

from psycopg import Connection

from app.ingest.extract import NUMBERED


def public_sources(
    connection: Connection,
    user_id: str,
    sources: tuple[dict[str, object], ...],
) -> tuple[dict[str, object], ...]:
    public = []
    for source in sources:
        row = connection.execute(
            "SELECT filename FROM documents WHERE id = %s AND user_id = %s",
            (source["document_id"], user_id),
        ).fetchone()
        if row is None:
            continue
        result = {**source, "filename": row[0]}
        if PurePath(row[0]).suffix.lower() not in NUMBERED:
            result.pop("page_number", None)
        public.append(result)
    return tuple(public)
