import re
from typing import Literal

import numpy as np

from app.retrieval.embedder import Embedder

Intent = Literal["question", "summary", "small_talk"]

EXAMPLES: dict[Intent, tuple[str, ...]] = {
    "question": (
        "What does this document say about the topic?",
        "Explain this passage.",
        "Where does the document describe this?",
    ),
    "summary": (
        "Summarize this document.",
        "Give me the main points.",
        "Provide a short overview of these files.",
    ),
    "small_talk": (
        "Hello there.",
        "Hi, how are you?",
        "Thanks, goodbye.",
    ),
}


class MiniLMIntentClassifier:
    def __init__(self, embedder: Embedder) -> None:
        self.embedder = embedder
        self.labels = list(EXAMPLES)
        examples = [text for values in EXAMPLES.values() for text in values]
        vectors = self.embedder.embed(examples)
        offset = 0
        self.prototypes = []
        for label in self.labels:
            count = len(EXAMPLES[label])
            prototype = vectors[offset : offset + count].mean(axis=0)
            prototype /= np.linalg.norm(prototype)
            self.prototypes.append(prototype)
            offset += count

    def classify(self, text: str) -> Intent:
        vector = self.embedder.embed([text])[0]
        vector /= np.linalg.norm(vector)
        scores = [float(np.dot(vector, prototype)) for prototype in self.prototypes]
        intent = self.labels[int(np.argmax(scores))]
        question = bool(
            re.search(
                r"\?|\b(?:what|where|when|who|why|how|which|does|do|did|is|are|"
                r"can|could|would|should|explain|describe|tell me|show me|"
                r"compare|contrast)\b",
                text,
                re.IGNORECASE,
            )
        )
        summary = bool(
            re.search(
                r"\b(?:summari[sz]e|summary|overview|main points)\b",
                text,
                re.IGNORECASE,
            )
        )
        if intent == "summary" and question and not summary:
            return "question"
        if intent == "small_talk":
            if question or scores[2] - max(scores[0], scores[1]) < 0.08:
                return "question"
        return intent
