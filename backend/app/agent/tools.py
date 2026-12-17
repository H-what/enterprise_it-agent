import json
from typing import Annotated, Literal

from langchain_core.messages import ToolMessage
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Category = Literal["vpn", "windows", "printer", "software", "account", "other"]
Text = Annotated[str, StringConstraints(min_length=1)]


class Tool(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class search_knowledge(Tool):
    """检索企业 IT 知识库。"""

    query: Text = Field(max_length=500)


class query_ticket(Tool):
    """查询本人工单，按编号精确查询或按类别查找候选。"""

    ticket_id: str | None = Field(default=None, pattern=r"^IT-[0-9]+$")
    category: Category | None = None


class create_ticket(Tool):
    """用户明确要求建单时提交草稿，仅记录用户确认的事实，等待人工审批。"""

    title: Text = Field(max_length=120)
    description: Text = Field(max_length=2000)
    category: Category
    priority: Literal["low", "normal", "high"] = "normal"


class final_answer(Tool):
    """提交答案。answer 可组合工单编号和带来源的知识建议，其余类型无需正文。"""

    kind: Literal["answer", "greeting", "capabilities", "clarify", "not_found"] = (
        "answer"
    )
    ticket_ids: list[Text] = Field(default_factory=list)
    knowledge_answer: str = Field(default="", max_length=3000)
    source_ids: list[Text] = Field(default_factory=list)


TOOLS = [search_knowledge, query_ticket, create_ticket, final_answer]
SCHEMAS = {tool.__name__: tool for tool in TOOLS}


def result(call_id: str, data, *, error=False) -> ToolMessage:
    return ToolMessage(
        tool_call_id=call_id,
        status="error" if error else "success",
        content=json.dumps(data, ensure_ascii=False),
    )


def retrieve(query: str, call_id: str) -> list[dict]:
    from app.rag.retriever import search

    return [
        {
            "source_id": f"{call_id}-{i}",
            "document": doc.metadata.get("source") or "unknown",
            "page": doc.metadata.get("page"),
            "content": doc.page_content[:1000],
        }
        for i, doc in enumerate(search(query)[:4], 1)
        if doc.page_content.strip()
    ]
