import os
import tempfile
from hashlib import sha256
from pathlib import Path
from threading import Lock, RLock

import faiss
import numpy as np


class SessionIndexStore:
    def __init__(self, directory: str | Path = "data/faiss") -> None:
        self.directory = Path(directory)
        self._guard = Lock()
        self._session_locks: dict[str, RLock] = {}

    def lock_for(self, session_id: str) -> RLock:
        with self._guard:
            return self._session_locks.setdefault(session_id, RLock())

    def path_for(self, session_id: str) -> Path:
        name = sha256(session_id.encode()).hexdigest()
        return self.directory / f"{name}.faiss"

    def snapshot(self, session_id: str) -> bytes | None:
        path = self.path_for(session_id)
        return path.read_bytes() if path.exists() else None

    def restore(self, session_id: str, snapshot: bytes | None) -> None:
        path = self.path_for(session_id)
        if snapshot is None:
            path.unlink(missing_ok=True)
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as file:
            file.write(snapshot)
        os.replace(file.name, path)

    def load(self, session_id: str, dimension: int | None = None) -> faiss.Index:
        path = self.path_for(session_id)
        if path.exists():
            return faiss.read_index(str(path))
        if dimension is None:
            raise FileNotFoundError(f"No vector index for session {session_id}.")
        return faiss.IndexIDMap2(faiss.IndexFlatIP(dimension))

    def add(self, session_id: str, ids: list[int], vectors: np.ndarray) -> None:
        if not ids:
            return
        normalized = np.asarray(vectors, dtype=np.float32).copy()
        faiss.normalize_L2(normalized)
        index = self.load(session_id, normalized.shape[1])
        index.add_with_ids(normalized, np.asarray(ids, dtype=np.int64))
        self.save(session_id, index)

    def remove(self, session_id: str, ids: list[int]) -> None:
        if not ids:
            return
        index = self.load(session_id)
        index.remove_ids(np.asarray(ids, dtype=np.int64))
        if index.ntotal:
            self.save(session_id, index)
        else:
            self.path_for(session_id).unlink(missing_ok=True)

    def save(self, session_id: str, index: faiss.Index) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.path_for(session_id)
        with tempfile.NamedTemporaryFile(
            dir=self.directory, suffix=".faiss", delete=False
        ) as file:
            temporary_path = file.name
        try:
            faiss.write_index(index, temporary_path)
            os.replace(temporary_path, path)
        finally:
            Path(temporary_path).unlink(missing_ok=True)
