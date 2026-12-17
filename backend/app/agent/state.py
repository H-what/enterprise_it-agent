from dataclasses import dataclass

from langgraph.graph import MessagesState


@dataclass(frozen=True)
class AgentContext:
    user_id: int
    thread_id: str
    turn_id: str
    owner: str
    version: int


class AgentState(MessagesState, total=False):
    turn_id: str
    summary: dict
    pending_ticket: dict | None
    turn_evidence: dict
    tool_call_count: int
    llm_call_count: int
    final_answer_retry_count: int
    final_response: dict | None
    create_attempted: bool
    route: str
    feedback: str


def init_turn(state: AgentState) -> dict:
    return {
        "pending_ticket": None,
        "final_response": None,
        "create_attempted": False,
        "tool_call_count": 0,
        "llm_call_count": 0,
        "final_answer_retry_count": 0,
        "turn_evidence": {
            "sources": {},
            "queried_tickets": {},
            "created_tickets": {},
            "outcomes": [],
        },
        "feedback": "",
        "route": "agent",
    }
