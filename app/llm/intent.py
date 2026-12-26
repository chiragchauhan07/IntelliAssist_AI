import re
from typing import Literal

Intent = Literal["small_talk", "overview", "question"]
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


def classify_intent(text: str) -> Intent:
    words = re.findall(r"\w+", text.lower().replace("'", ""))
    if re.fullmatch(
        r"(?:(?:hi+|hello|hey|good morning|good afternoon|good evening|thanks|"
        r"thank you|thanks a lot|thank you very much|bye|goodbye|"
        r"good night|see you)(?: |$))+",
        " ".join(words),
    ):
        return "small_talk"
    terms = set(words)
    if terms & OVERVIEW_WORDS and terms <= OVERVIEW_WORDS | OVERVIEW_FILLERS:
        return "overview"
    return "question"
