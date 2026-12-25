from typing import Protocol

import numpy as np
from fastembed import TextEmbedding


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> np.ndarray: ...


class FastEmbedder:
    def __init__(self) -> None:
        self.model = TextEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2")

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.asarray(list(self.model.embed(texts)), dtype=np.float32)
