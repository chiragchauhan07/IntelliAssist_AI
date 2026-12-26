from typing import Protocol

import numpy as np
from fastembed import TextEmbedding


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> np.ndarray: ...


class FastEmbedder:
    name = "sentence-transformers/all-MiniLM-L6-v2"

    def __init__(self) -> None:
        self.model = TextEmbedding(model_name=self.name)

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.asarray(list(self.model.embed(texts)), dtype=np.float32)
