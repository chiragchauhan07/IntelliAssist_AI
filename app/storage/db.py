from psycopg import Connection, connect
from psycopg.types.json import Jsonb

from app.config import settings


def open_db() -> Connection:
    return connect(
        settings.database_url, autocommit=True, sslmode="require", connect_timeout=10
    )


def save_exchange(
    connection: Connection,
    user_id: str,
    question: str,
    answer: str,
    sources: tuple[dict[str, object], ...] = (),
) -> None:
    with connection.transaction(), connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO messages (user_id, role, content, sources) "
            "VALUES (%s, %s, %s, %s)",
            (
                (user_id, "user", question, Jsonb([])),
                (user_id, "assistant", answer, Jsonb(sources)),
            ),
        )


def recent_messages(
    connection: Connection, user_id: str, limit: int = 6
) -> list[tuple[str, str]]:
    rows = connection.execute(
        """SELECT role, content FROM messages
           WHERE user_id = %s ORDER BY id DESC LIMIT %s""",
        (user_id, limit),
    ).fetchall()
    return list(reversed(rows))
