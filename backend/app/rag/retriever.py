"""PGVector 向量库：入库与检索。"""

from functools import cache
from uuid import uuid4

from langchain_core.documents import Document
from langchain_postgres import PGVector
from sqlalchemy import delete, text

from app.core.config import settings
from app.rag.embedding import get_embeddings

COLLECTION_NAME = "it_knowledge"


@cache
def _get_vector_store() -> PGVector:
    return PGVector(
        embeddings=get_embeddings(),
        collection_name=COLLECTION_NAME,
        connection=settings.pg_connection,
        engine_args={
            "pool_pre_ping": True,
            "pool_timeout": 5,
            "connect_args": {
                "connect_timeout": 5,
                "options": "-c lock_timeout=3000 -c statement_timeout=30000",
            },
        },
    )


class VersionConflict(Exception):
    """同名文档已有相同或更高的成功版本。"""


def reserve_version() -> int:
    """先取号再解析，关闭会话不会归还 PostgreSQL 序列号。"""
    with _get_vector_store().session_maker() as session:
        return session.scalar(text("SELECT nextval('document_version_seq')"))


def add_documents(documents: list[Document], *, version: int | None = None) -> int:
    """按 collection 和文件名原子替换整份文档，包括旧版尾部切片。"""
    if not documents:
        raise ValueError("缺少文档切片")
    source = documents[0].metadata["source"]
    if not source or any(doc.metadata["source"] != source for doc in documents):
        raise ValueError("一次只能替换一份文档")

    if version is None:
        version = reserve_version()
    store = _get_vector_store()
    # 外部调用在事务前完成，避免占用数据库连接和同名文档锁。
    vectors = store.embeddings.embed_documents([d.page_content for d in documents])
    if len(vectors) != len(documents):
        raise ValueError("向量数量与切片数量不符")

    row = store.EmbeddingStore
    with store.session_maker() as session, session.begin():
        collection = store.get_collection(session)
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"{collection.uuid}:{source}"},
        )
        # 首次替换存量文档也可直接插入。后续切片写入失败时，版本号一同回滚。
        published = session.scalar(
            text("""
                INSERT INTO knowledge_documents
                    (collection_id, source, current_version, chunk_count)
                VALUES (:collection, :source, :version, :count)
                ON CONFLICT (collection_id, source) DO UPDATE SET
                    current_version = EXCLUDED.current_version,
                    chunk_count = EXCLUDED.chunk_count,
                    updated_at = clock_timestamp()
                WHERE knowledge_documents.current_version < EXCLUDED.current_version
                RETURNING current_version
            """),
            {
                "collection": collection.uuid,
                "source": source,
                "version": version,
                "count": len(documents),
            },
        )
        if published is None:
            raise VersionConflict(source)
        session.execute(
            delete(row).where(
                row.collection_id == collection.uuid,
                row.cmetadata.contains({"source": source}),
            )
        )
        session.add_all(
            row(
                id=str(uuid4()),
                collection_id=collection.uuid,
                embedding=vector,
                document=doc.page_content,
                cmetadata=doc.metadata,
            )
            for doc, vector in zip(documents, vectors, strict=True)
        )
    return len(documents)


def search(query: str, k: int = 4) -> list[Document]:
    """相似度检索 Top-K，返回带 metadata（含 source）的 Document。"""
    store = _get_vector_store()
    return store.similarity_search(query, k=k)
