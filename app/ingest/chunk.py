from dataclasses import dataclass

from langchain_text_splitters import RecursiveCharacterTextSplitter


@dataclass(frozen=True)
class Chunk:
    page_number: int
    start_offset: int
    end_offset: int
    text: str


def split_pages(pages: list[str]) -> list[Chunk]:
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=900,
        chunk_overlap=150,
        add_start_index=True,
        strip_whitespace=False,
    )
    chunks: list[Chunk] = []
    for page_number, page_text in enumerate(pages, start=1):
        for document in splitter.create_documents([page_text]):
            start = document.metadata["start_index"]
            chunk_text = document.page_content
            if not chunk_text.strip():
                continue
            chunks.append(
                Chunk(page_number, start, start + len(chunk_text), chunk_text)
            )
    return chunks
