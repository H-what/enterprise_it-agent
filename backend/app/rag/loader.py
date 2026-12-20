"""限制单份文档的提取量，保留 PDF 页码。"""

from pathlib import Path

from langchain_core.documents import Document
from pypdf import PdfReader

MAX_PAGES = 200
MAX_CHARS = 250_000


class DocumentTooLarge(ValueError):
    pass


def load_document(path: Path) -> list[Document]:
    documents = []
    remaining = MAX_CHARS

    def append(text: str, **metadata):
        nonlocal remaining
        remaining -= len(text)
        if remaining < 0:
            raise DocumentTooLarge(f"文档不能超过 {MAX_CHARS} 个字符")
        if "\x00" in text:
            raise ValueError("文本包含空字符")
        if text.strip():
            documents.append(
                Document(page_content=text, metadata={"source": path.name, **metadata})
            )

    suffix = path.suffix.lower()
    if suffix == ".txt":
        append(path.read_text(encoding="utf-8-sig"))
    elif suffix == ".pdf":
        with path.open("rb") as stream:
            reader = PdfReader(stream)
            if reader.is_encrypted:
                raise ValueError("PDF 已加密")
            if len(reader.pages) > MAX_PAGES:
                raise DocumentTooLarge(f"PDF 不能超过 {MAX_PAGES} 页")
            for number, page in enumerate(reader.pages, 1):
                append(page.extract_text() or "", page=number)
    else:
        raise ValueError("不支持的文件类型")
    return documents
