"""文档加载：读取 TXT / PDF 并提取文本。"""

from pathlib import Path

from langchain_core.documents import Document
from pypdf import PdfReader


def _load_text(path: Path) -> list[Document]:
    text = path.read_text(encoding="utf-8")
    return [Document(page_content=text, metadata={"source": path.name})]


def _load_pdf(path: Path) -> list[Document]:
    reader = PdfReader(str(path))
    documents: list[Document] = []
    for i, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        documents.append(
            Document(
                page_content=text,
                metadata={"source": path.name, "page": i + 1},
            )
        )
    return documents


def load_document(path: Path) -> list[Document]:
    """根据扩展名分发到对应加载器，返回 Document 列表。"""
    suffix = path.suffix.lower()
    if suffix == ".txt":
        return _load_text(path)
    if suffix == ".pdf":
        return _load_pdf(path)
    raise ValueError(f"不支持的文件类型：{suffix}（仅支持 .txt / .pdf）")
