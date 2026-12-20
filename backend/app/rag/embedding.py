"""Embedding 实例构造。"""

from langchain_openai import OpenAIEmbeddings

from app.core.config import settings


def get_embeddings() -> OpenAIEmbeddings:
    """返回指向 DashScope 的 Embedding 实例（text-embedding-v3）。"""
    return OpenAIEmbeddings(
        model=settings.qwen_embedding_model,
        base_url=settings.qwen_base_url,
        api_key=settings.qwen_api_key,
        chunk_size=10,
        timeout=30,
        max_retries=0,
        # DashScope 兼容接口只接受原文 str/list[str]，不收 tiktoken 的 token id 数组
        check_embedding_ctx_length=False,
    )
