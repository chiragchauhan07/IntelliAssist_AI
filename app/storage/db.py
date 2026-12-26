import json
import sqlite3
from pathlib import Path


def connect(database: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database, check_same_thread=False)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY,
            session_id TEXT NOT NULL,
            filename TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pages (
            document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page_number INTEGER NOT NULL,
            page_text TEXT NOT NULL,
            PRIMARY KEY (document_id, page_number)
        );

        CREATE TABLE IF NOT EXISTS chunks (
            id INTEGER PRIMARY KEY,
            document_id INTEGER NOT NULL,
            page_number INTEGER NOT NULL,
            start_offset INTEGER NOT NULL,
            end_offset INTEGER NOT NULL,
            FOREIGN KEY (document_id, page_number)
                REFERENCES pages(document_id, page_number) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
            content TEXT NOT NULL,
            sources TEXT NOT NULL DEFAULT '[]'
        );

        CREATE TABLE IF NOT EXISTS document_insights (
            document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            kind TEXT NOT NULL,
            content TEXT NOT NULL,
            PRIMARY KEY (document_id, kind)
        );
        """
    )


def save_exchange(
    connection: sqlite3.Connection,
    session_id: str,
    question: str,
    answer: str,
    sources: tuple[dict[str, object], ...] = (),
) -> None:
    with connection:
        connection.executemany(
            "INSERT INTO messages (session_id, role, content, sources) "
            "VALUES (?, ?, ?, ?)",
            (
                (session_id, "user", question, "[]"),
                (session_id, "assistant", answer, json.dumps(sources)),
            ),
        )


def recent_messages(
    connection: sqlite3.Connection, session_id: str, limit: int = 6
) -> list[tuple[str, str]]:
    rows = connection.execute(
        """SELECT role, content FROM messages
           WHERE session_id = ? ORDER BY id DESC LIMIT ?""",
        (session_id, limit),
    ).fetchall()
    return list(reversed(rows))
