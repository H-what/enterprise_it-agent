"""聊天接口：RAG 问答（检索知识库 + 调用通义千问）。"""

from fastapi import APIRouter
from langchain_core.documents import Document
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from app.core.config import settings
from app.rag import retriever

router = APIRouter()

_PROMPT_TEMPLATE = """根据以下文档片段回答用户问题，并在回答末尾标注引用的片段编号（如 [1][2]）。
如果所有片段都与问题无关，只回答"知识库中未找到相关内容"，不要编造。

{context}

问题：{question}"""


class ChatRequest(BaseModel):
    message: str


class Source(BaseModel):
    document: str
    content: str


class ChatResponse(BaseModel):
    reply: str
    sources: list[Source] = []


def _build_llm() -> ChatOpenAI:
    return ChatOpenAI(
        model=settings.qwen_chat_model,
        base_url=settings.qwen_base_url,
        api_key=settings.qwen_api_key,
        temperature=0.7,
    )


def _build_context(docs: list[Document]) -> tuple[str, list[Source]]:
    parts: list[str] = []
    sources: list[Source] = []
    for i, doc in enumerate(docs, start=1):
        parts.append(f"[{i}] {doc.page_content}")
        sources.append(
            Source(
                document=doc.metadata.get("source", "unknown"),
                content=doc.page_content,
            )
        )
    return "\n\n".join(parts), sources


@router.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    if not settings.qwen_api_key:
        return ChatResponse(
            reply="错误：未配置 QWEN_API_KEY。请将 .env.example 复制为 .env 并填写。",
            sources=[],
        )
    try:
        docs = retriever.search(req.message, k=4)
        if not docs:
            return ChatResponse(reply="知识库中未找到相关内容。", sources=[])
        context, sources = _build_context(docs)
        prompt = _PROMPT_TEMPLATE.format(context=context, question=req.message)
        message = _build_llm().invoke(prompt)
        return ChatResponse(reply=str(message.content), sources=sources)
    except Exception as exc:  # noqa: BLE001 - 对外返回可读错误
        return ChatResponse(reply=f"模型调用失败：{exc}", sources=[])
