from dataclasses import dataclass, field

from langgraph.graph import MessagesState

from app.services.budget import TurnBudget


@dataclass(frozen=True)
class AgentContext:
    user_id: int
    thread_id: str
    turn_id: str
    owner: str
    version: int
    budget: TurnBudget | None = field(default=None, compare=False, repr=False)

    def check_budget(self):
        if self.budget is not None:
            self.budget.check()

    def elapsed_ms(self):
        return self.budget.elapsed_ms() if self.budget is not None else 0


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
