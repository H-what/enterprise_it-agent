"""PGVector 向量库：入库与检索。"""

from langchain_core.documents import Document
from langchain_postgres import PGVector

from app.core.config import settings
from app.rag.embedding import get_embeddings

COLLECTION_NAME = "it_knowledge"


def _get_vector_store() -> PGVector:
    return PGVector(
        embeddings=get_embeddings(),
        collection_name=COLLECTION_NAME,
        connection=settings.pg_connection,
        engine_args={
            "connect_args": {
                "connect_timeout": 5,
                "options": "-c lock_timeout=3000 -c statement_timeout=30000",
            }
        },
    )


def _make_ids(documents: list[Document]) -> list[str]:
    """为每个切片生成确定性 id（`文件名:序号`）。

    配合 PGVector 的 upsert（on_conflict_do_update），同一文件重传时
    相同序号切片会覆盖更新，从而避免重复向量。
    """
    counts: dict[str, int] = {}
    ids: list[str] = []
    for doc in documents:
        source = doc.metadata.get("source", "unknown")
        idx = counts.get(source, 0)
        counts[source] = idx + 1
        ids.append(f"{source}:{idx}")
    return ids


def add_documents(documents: list[Document]) -> int:
    """入库（同 source 重传即覆盖），返回切片数。"""
    store = _get_vector_store()
    result_ids = store.add_documents(documents, ids=_make_ids(documents))
    return len(result_ids)


def search(query: str, k: int = 4) -> list[Document]:
    """相似度检索 Top-K，返回带 metadata（含 source）的 Document。"""
    store = _get_vector_store()
    return store.similarity_search(query, k=k)
