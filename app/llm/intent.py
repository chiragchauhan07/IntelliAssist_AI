import re
from typing import Literal

import numpy as np

from app.retrieval.embedder import Embedder

Intent = Literal["small_talk", "overview", "question"]
EXAMPLES = {
    "question": (
        "What does this document say about the topic?",
        "Explain this passage.",
        "Where does the document describe this?",
    ),
    "small_talk": ("Hello there.", "Hi, how are you?", "Thanks, goodbye."),
}
OVERVIEW_WORDS = {
    "summarize",
    "summarise",
    "summary",
    "overview",
    "tldr",
    "about",
    "cover",
}
OVERVIEW_FILLERS = {
    "the",
    "this",
    "my",
    "all",
    "document",
    "documents",
    "pdf",
    "what",
    "is",
    "give",
    "me",
    "a",
    "an",
    "of",
    "file",
    "entire",
    "whole",
    "s",
    "whats",
}


def is_overview_request(text: str) -> bool:
    words = set(re.findall(r"[a-z0-9]+", text.lower().replace("'", "")))
    return bool(words & OVERVIEW_WORDS) and words <= OVERVIEW_WORDS | OVERVIEW_FILLERS


class MiniLMIntentClassifier:
    def __init__(self, embedder: Embedder) -> None:
        self.embedder = embedder
        self.labels = list(EXAMPLES)
        examples = [text for values in EXAMPLES.values() for text in values]
        vectors = self.embedder.embed(examples)
        self.prototypes = []
        offset = 0
        for label in self.labels:
            count = len(EXAMPLES[label])
            prototype = vectors[offset : offset + count].mean(axis=0)
            prototype /= np.linalg.norm(prototype)
            self.prototypes.append(prototype)
            offset += count

    def classify(self, text: str) -> Intent:
        if is_overview_request(text):
            return "overview"
        vector = self.embedder.embed([text])[0]
        vector /= np.linalg.norm(vector)
        scores = [float(np.dot(vector, prototype)) for prototype in self.prototypes]
        small_talk = scores[self.labels.index("small_talk")]
        question = scores[self.labels.index("question")]
        words = set(re.findall(r"[a-z]+", text.lower()))
        if (
            small_talk > question + 0.08
            and "?" not in text
            and not words & {"what", "where", "when", "who", "why", "how", "which"}
        ):
            return "small_talk"
        return "question"
