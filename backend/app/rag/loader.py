"""限制单份文档的提取量，保留 PDF 页码。"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from langchain_core.documents import Document
from pypdf import PageObject, PdfReader

MAX_PAGES = 200
MAX_CHARS = 250_000


class DocumentTooLarge(ValueError):
    pass


@dataclass
class ParsedDocument:
    documents: list[Document] = field(default_factory=list)
    skipped_pages: list[int] = field(default_factory=list)
    image_pages: list[int] = field(default_factory=list)


def load_document(path: Path) -> list[Document]:
    """供本地批量导入使用。"""
    with path.open("rb") as stream:
        return load_stream(path.name, stream).documents


def _extract_page(page: PageObject) -> tuple[str, bool]:
    """复用文本提取时的绘制指令，识别内联图片和页面直接引用的图片。"""
    has_image = False

    def inspect(op, args, cm, tm):
        nonlocal has_image
        if op == b"INLINE IMAGE":
            has_image = True
        elif op == b"Do" and args and not has_image:
            resources = page.get_inherited("/Resources", {})
            objects = resources.get("/XObject")
            obj = objects.get_object().get(args[0]) if objects else None
            if obj and obj.get_object().get("/Subtype") == "/Image":
                has_image = True

    text = page.extract_text(visitor_operand_before=inspect) or ""
    return text, has_image


def load_stream(filename: str, stream: BinaryIO) -> ParsedDocument:
    """从流开头读取，调用方保留流的所有权。"""
    result = ParsedDocument()
    remaining = MAX_CHARS

    def append(text: str, **metadata):
        nonlocal remaining
        remaining -= len(text)
        if remaining < 0:
            raise DocumentTooLarge(f"文档不能超过 {MAX_CHARS} 个字符")
        if "\x00" in text:
            raise ValueError("文本包含空字符")
        if text.strip():
            result.documents.append(
                Document(page_content=text, metadata={"source": filename, **metadata})
            )

    suffix = Path(filename).suffix.lower()
    stream.seek(0)
    is_pdf = stream.read(5) == b"%PDF-"
    stream.seek(0)
    if is_pdf != (suffix == ".pdf"):
        raise ValueError("文件头与扩展名不符")
    if suffix == ".txt":
        # 每个字符最多 4 字节，另留 3 字节 BOM，多读 1 字节判断超限。
        limit = MAX_CHARS * 4 + 3
        raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise DocumentTooLarge(f"文档不能超过 {MAX_CHARS} 个字符")
        append(raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n"))
    elif suffix == ".pdf":
        with PdfReader(stream) as reader:
            if reader.is_encrypted:
                raise ValueError("PDF 已加密")
            if len(reader.pages) > MAX_PAGES:
                raise DocumentTooLarge(f"PDF 不能超过 {MAX_PAGES} 页")
            for number, page in enumerate(reader.pages, 1):
                text, has_image = _extract_page(page)
                append(text, page=number)
                if not text.strip():
                    result.skipped_pages.append(number)
                elif has_image:
                    result.image_pages.append(number)
    else:
        raise ValueError("不支持的文件类型")
    return result
