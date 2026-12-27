from uuid import UUID

from psycopg import Connection, connect
from psycopg.types.json import Jsonb

from app.config import settings


def open_db() -> Connection:
    return connect(
        settings.database_url, autocommit=True, sslmode="require", connect_timeout=10
    )


def list_conversations(connection: Connection, user_id: str) -> list[dict]:
    return [
        dict(id=str(i), title=t, updated_at=u, question=q, source_id=doc)
        for i, t, u, q, doc in connection.execute(
            """SELECT c.id,c.title,c.updated_at,
                      (SELECT content FROM messages
                       WHERE user_id=c.user_id AND conversation_id=c.id AND role='user'
                       ORDER BY id LIMIT 1),
                      (SELECT sources->0->'document_id' FROM messages
                       WHERE user_id=c.user_id AND conversation_id=c.id
                         AND role='assistant' AND sources <> '[]'
                       ORDER BY id LIMIT 1)
               FROM conversations c WHERE c.user_id=%s ORDER BY c.updated_at DESC""",
            (user_id,),
        ).fetchall()
    ]


def conversation_exists(
    connection: Connection, user_id: str, conversation_id: UUID
) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM conversations WHERE user_id=%s AND id=%s",
            (user_id, conversation_id),
        ).fetchone()
        is not None
    )


def save_exchange(
    connection: Connection,
    user_id: str,
    conversation_id: UUID | None,
    question: str,
    answer: str,
    sources: tuple[dict[str, object], ...] = (),
) -> UUID:
    with connection.transaction():
        if conversation_id is None:
            conversation_id = connection.execute(
                "INSERT INTO conversations(user_id,title) VALUES (%s,%s) RETURNING id",
                (user_id, question[:80]),
            ).fetchone()[0]
        else:
            connection.execute(
                "UPDATE conversations SET updated_at=now() WHERE user_id=%s AND id=%s",
                (user_id, conversation_id),
            )
        connection.execute(
            "INSERT INTO messages(user_id,conversation_id,role,content,sources) "
            "VALUES (%s,%s,'user',%s,'[]'), (%s,%s,'assistant',%s,%s)",
            (
                user_id,
                conversation_id,
                question,
                user_id,
                conversation_id,
                answer,
                Jsonb(sources),
            ),
        )
    return conversation_id


def recent_messages(
    connection: Connection, user_id: str, conversation_id: UUID, limit: int = 6
) -> list[tuple[str, str]]:
    rows = connection.execute(
        "SELECT role,content FROM messages WHERE user_id=%s AND conversation_id=%s "
        "ORDER BY id DESC LIMIT %s",
        (user_id, conversation_id, limit),
    ).fetchall()
    return list(reversed(rows))
