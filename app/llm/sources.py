from pathlib import PurePath

from psycopg import Connection

from app.ingest.extract import NUMBERED


def public_sources(
    connection: Connection,
    user_id: str,
    sources: tuple[dict[str, object], ...],
) -> tuple[dict[str, object], ...]:
    if not sources:
        return ()
    names = dict(
        connection.execute(
            "SELECT id,filename FROM documents WHERE user_id=%s AND id=ANY(%s)",
            (user_id, [s["document_id"] for s in sources]),
        ).fetchall()
    )
    public = []
    for source in sources:
        filename = names.get(source["document_id"])
        if filename is None:
            continue
        result = {**source, "filename": filename}
        if PurePath(filename).suffix.lower() not in NUMBERED:
            result.pop("page_number", None)
        public.append(result)
    return tuple(public)
