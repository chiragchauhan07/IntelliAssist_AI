from collections.abc import Iterator

from langchain_google_genai import ChatGoogleGenerativeAI

PRIMARY_MODEL = "gemini-3.1-flash-lite"
FALLBACK_MODEL = "gemini-4-hydrogen"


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

    def stream(self, prompt: str) -> Iterator[str]:
        for chunk in self.chat.stream(prompt):
            text = _text_content(chunk.content)
            if text:
                yield text
