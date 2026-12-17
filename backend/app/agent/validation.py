import re

from .tools import final_answer

TEMPLATES = {
    "greeting": "你好，请问需要什么 IT 帮助？",
    "capabilities": "我可以检索 IT 知识库、查询本人工单或协助创建工单。",
    "clarify": "请补充故障现象、已尝试的操作或要查询的工单编号。",
    "not_found": "未找到符合条件的记录。",
}


def validate(answer: final_answer, evidence: dict) -> None:
    text = answer.knowledge_answer
    if answer.kind != "answer":
        if text or answer.source_ids or answer.ticket_ids:
            raise ValueError("模板回答不能附加正文、来源或工单")
        if answer.kind == "not_found" and not any(
            x.endswith("_empty") for x in evidence["outcomes"]
        ):
            raise ValueError("本轮没有查无结果的证据")
        return
    known = set(evidence["queried_tickets"])
    known.update(t["ticket_id"] for t in evidence["created_tickets"].values())
    if set(answer.ticket_ids) - known:
        raise ValueError("只能使用本轮查询或创建的工单编号")
    if (
        bool(text) != bool(answer.source_ids)
        or set(answer.source_ids) - evidence["sources"].keys()
    ):
        raise ValueError("知识回答必须同时提供正文和本轮有效来源编号")
    if re.search(r"IT[-－ ]*\d+|工单|建单|报修成功|ticket", text, re.IGNORECASE):
        raise ValueError("知识正文仅用于技术建议，工单信息请用 ticket_ids")
    if not (
        text
        or answer.ticket_ids
        or evidence["created_tickets"]
        or "cancel" in evidence["outcomes"]
    ):
        raise ValueError("请提交有依据的回答或选择澄清等模板")


def render(evidence: dict, answer: final_answer | None = None) -> dict:
    queried = evidence["queried_tickets"]
    created = {t["ticket_id"]: t for t in evidence["created_tickets"].values()}
    cards = {**created, **queried}
    selected = dict.fromkeys([*created, *(answer.ticket_ids if answer else queried)])
    lines = []
    for key in selected:
        ticket = cards[key]
        prefix = "已创建工单" if key in created else "工单"
        updated = ticket.get("updated_at")
        lines.append(
            f"{prefix} {key}，状态 {ticket['status']}"
            + (f"，更新时间 {updated}" if updated else "")
            + "。"
        )
    outcomes = evidence["outcomes"]
    if "cancel" in outcomes:
        lines.append("已取消本次建单申请。")
    if answer:
        if answer.knowledge_answer:
            lines.append(answer.knowledge_answer)
        elif answer.kind in TEMPLATES:
            lines.append(TEMPLATES[answer.kind])
    else:
        lines.append("未能完成全部请求，请补充问题详情或稍后重试。")
    for name, label in [
        ("query_ticket", "工单查询"),
        ("search_knowledge", "知识检索"),
        ("create_ticket", "草稿准备"),
    ]:
        if name + "_error" in outcomes:
            lines.append(f"本轮有{label}失败，已有结果仅代表成功获取时的快照。")
    partial = not answer or any(x.endswith("_error") for x in outcomes)
    return {
        "reply": "\n".join(lines),
        "tickets": [cards[k] for k in selected],
        "sources": [evidence["sources"][k] for k in dict.fromkeys(answer.source_ids)]
        if answer
        else [],
        "status": "partial" if partial else "completed",
    }
