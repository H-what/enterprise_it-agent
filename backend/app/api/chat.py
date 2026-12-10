"""聊天接口：调用通义千问模型。"""

from fastapi import APIRouter
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from app.core.config import settings

router = APIRouter()


class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    reply: str


def _build_llm() -> ChatOpenAI:
    return ChatOpenAI(
        model=settings.qwen_chat_model,
        base_url=settings.qwen_base_url,
        api_key=settings.qwen_api_key,
        temperature=0.7,
    )


@router.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    if not settings.qwen_api_key:
        return ChatResponse(reply="错误：未配置 QWEN_API_KEY。请将 .env.example 复制为 .env 并填写。")
    try:
        message = _build_llm().invoke(req.message)
        return ChatResponse(reply=str(message.content))
    except Exception as exc:  # noqa: BLE001 - 对外返回可读错误
        return ChatResponse(reply=f"模型调用失败：{exc}")
