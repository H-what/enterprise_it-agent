"""文本切片。"""

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

# 分隔符优先级：段落 → 换行 → 中文句末标点 → 逗号 → 空格 → 单字符
_SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""]


def split_documents(
    documents: list[Document],
    chunk_size: int = 800,
    chunk_overlap: int = 150,
) -> list[Document]:
    """按语义边界递归切片，返回切片后的 Document 列表。"""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=_SEPARATORS,
    )
    return splitter.split_documents(documents)
