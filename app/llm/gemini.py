from collections.abc import Callable, Iterator
from typing import TypeVar

from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel

from app.progress import step

PRIMARY_MODEL = "gemini-3.1-flash-lite"
FALLBACK_MODEL = "gemini-4-hydrogen"
T = TypeVar("T")


def _text_content(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        )
    return ""


class GeminiModel:
    def __init__(self, model_name: str, api_key: str) -> None:
        self.model_name = model_name
        self.chat = ChatGoogleGenerativeAI(
            model=model_name, api_key=api_key, timeout=25, max_retries=0
        )

    def invoke(self, prompt: str) -> str:
        response = self.chat.invoke(prompt)
        return _text_content(response.content)

    def structured(self, prompt: str, schema: type[BaseModel]) -> BaseModel:
        return self.chat.with_structured_output(schema).invoke(prompt)

    def stream(self, prompt: str) -> Iterator[str]:
        for chunk in self.chat.stream(prompt):
            text = _text_content(chunk.content)
            if text:
                yield text


def _retryable(error: Exception) -> bool:
    for value in (error, error.__cause__, error.__context__):
        if value is None:
            continue
        code = getattr(value, "status_code", None) or getattr(value, "code", None)
        response = getattr(value, "response", None)
        code = code or getattr(response, "status_code", None)
        if code in (429, 500, 503, 504) or isinstance(value, TimeoutError):
            return True
        if "timeout" in type(value).__name__.lower():
            return True
    return False


def with_fallback(
    build_model: Callable[[str], GeminiModel],
    call: Callable[[GeminiModel], Iterator[T]],
    visible_text: Callable[[], bool] = lambda: False,
    start_model: str = PRIMARY_MODEL,
    allow_fallback: bool = True,
    operation: str = "generation",
) -> Iterator[tuple[str, T]]:
    names = [start_model]
    if allow_fallback and start_model != FALLBACK_MODEL:
        names.append(FALLBACK_MODEL)
    for name in names:
        try:
            label = "Rewrite follow-up" if operation == "rewrite" else "Generate answer"
            with step(operation, label, model=name, fallback=name == FALLBACK_MODEL):
                yield from ((name, item) for item in call(build_model(name)))
            return
        except Exception as error:
            if name == FALLBACK_MODEL or visible_text() or not _retryable(error):
                raise
