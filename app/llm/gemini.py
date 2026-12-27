from collections.abc import Callable, Iterator
from typing import TypeVar

from langchain_core.runnables import RunnableLambda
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


class TemporaryError(Exception):
    pass


class GeminiError(Exception):
    """A provider failure after any model fallback."""


def run_model(
    build: Callable[[str], GeminiModel],
    call: Callable[[GeminiModel], Iterator[T]],
    operation: str = "generation",
    start: str = PRIMARY_MODEL,
) -> Iterator[tuple[str, T]]:
    label = "Rewrite follow-up" if operation == "rewrite" else "Generate answer"

    limited = False

    def attempt(name: str) -> Iterator[tuple[str, T]]:
        nonlocal limited
        with step(operation, label, model=name, fallback=name == FALLBACK_MODEL):
            try:
                for value in call(build(name)):
                    yield name, value
            except Exception as error:
                # LangChain selects by exception type, while Gemini reports HTTP codes.
                for cause in (error, error.__cause__, error.__context__):
                    code = getattr(cause, "status_code", None) or getattr(
                        cause, "code", None
                    )
                    code = code or getattr(
                        getattr(cause, "response", None), "status_code", None
                    )
                    if code == 429:
                        limited = True
                    if code in (401, 403) or (
                        code == 400 and "api key" in str(cause).lower()
                    ):
                        raise GeminiError("invalid") from None
                    if (
                        code in (429, 500, 503, 504)
                        or isinstance(cause, TimeoutError)
                        or "timeout" in type(cause).__name__.lower()
                    ):
                        raise TemporaryError(code) from error
                raise

    def fallback(_: str) -> Iterator[tuple[str, T]]:
        yield from attempt(FALLBACK_MODEL)

    chain = RunnableLambda(attempt).with_fallbacks(
        [RunnableLambda(fallback)], exceptions_to_handle=(TemporaryError,)
    )
    try:
        if start == FALLBACK_MODEL:
            yield from attempt(start)
        else:
            yield from chain.stream(start)
    except Exception:
        if limited:
            raise GeminiError("quota") from None
        raise
