import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel

from app.agent import context


class Search(BaseModel):
    query: str


def test_long_history_does_not_block_next_question():
    messages = [
        HumanMessage("长" * 15000),
        AIMessage("请缩短输入"),
        HumanMessage("VPN"),
    ]
    assert (
        context.build_input({"messages": messages}, "system", [])[1:] == messages[-1:]
    )
    assert len(messages) == 3


def call(name="query_ticket"):
    return AIMessage(content="", tool_calls=[{"id": "c", "name": name, "args": {}}])


def result(data):
    return ToolMessage(content=json.dumps(data, ensure_ascii=False), tool_call_id="c")


def test_request_budget_includes_schema_prompt_summary_and_latest(monkeypatch):
    state = {"messages": [HumanMessage("还是不行")], "summary": {"issue": "VPN"}}
    request = context.build_input(state, "system", [Search])
    assert request[0].content.startswith("system") and "VPN" in request[0].content
    assert request[1:] == state["messages"]
    monkeypatch.setattr(context, "_INPUT_LIMIT", context._cost(request) + 2)
    assert context.build_input(state, "system", []) == request
    with pytest.raises(ValueError):
        context.build_input(state, "system", [Search])
    with pytest.raises(ValueError):
        context.build_input(state, "system" * 100, [])


@pytest.mark.parametrize(
    "batch", [[call()], [result({})], [call(), result({}), result({})]]
)
def test_unpaired(batch):
    with pytest.raises(ValueError):
        context.build_input({"messages": [HumanMessage("VPN"), *batch]}, "", [])


def test_old_tools_removed_together_and_current_preserved():
    messages = [
        HumanMessage("old"),
        call(),
        result("长" * 15000),
        AIMessage("answer"),
        HumanMessage("new"),
        call(),
        result({"ticket_id": "IT-1"}),
    ]
    request = context.build_input({"messages": messages}, "system", [])
    assert request[1:] == [messages[0], *messages[3:]]
    with pytest.raises(ValueError):
        context.build_input({"messages": [HumanMessage("长" * 15000)]}, "system", [])


def test_search_trims_whole_sources_without_renumbering_or_mutating():
    sources = [{"source_id": f"c-{i}", "content": "文" * 950} for i in range(4)]
    messages = [HumanMessage("VPN"), call("search_knowledge"), result(sources)]
    request = context.build_input({"messages": messages}, "system", [])
    assert json.loads(request[-1].content) == sources[:3]
    assert request[-1].tool_call_id == request[-2].tool_calls[0]["id"]
    assert json.loads(messages[-1].content) == sources


SUMMARY = {
    "issue": "VPN",
    "suggested_steps": ["restart"],
    "attempted_steps": [],
    "result": "unknown",
    "unresolved_questions": [],
    "ticket_ids": ["IT-1"],
}


@pytest.fixture
def model(monkeypatch):
    settings = SimpleNamespace(
        qwen_summary_model="summary",
        qwen_chat_model="chat",
        qwen_api_key="fake",
        qwen_base_url="https://example.invalid",
    )
    monkeypatch.setitem(
        sys.modules, "app.core.config", SimpleNamespace(settings=settings)
    )
    factory = Mock()
    monkeypatch.setattr(context, "ChatOpenAI", factory)
    factory.return_value.bind.return_value.invoke.return_value = AIMessage(
        json.dumps(SUMMARY)
    )
    return factory


@pytest.fixture
def state():
    return {
        "messages": add_messages(
            [],
            [
                HumanMessage("旧" * 8100),
                call(),
                result({"ticket_id": "IT-1"}),
                AIMessage("done"),
                HumanMessage("latest"),
                AIMessage("final"),
            ],
        ),
        "summary": {"issue": "prior"},
        "final_response": {"message_id": "final"},
    }


def test_incremental_update(state, model):
    update = context.summarize(state)
    assert model.call_args.kwargs["model"] == "summary"
    request = model.return_value.bind.return_value.invoke.call_args.args[0]
    assert "prior" in request[-1].content and "latest" not in request[-1].content
    assert update["summary"] == SUMMARY
    assert add_messages(state["messages"], update["messages"]) == state["messages"][-2:]
    assert "final_response" not in update


@pytest.mark.parametrize(
    "reply",
    [
        "bad JSON",
        "{}",
        json.dumps(dict(SUMMARY, ticket_ids=["IT-2"])),
        json.dumps(dict(SUMMARY, issue="x" * 5000)),
        TimeoutError(),
    ],
)
def test_summary_failure_is_atomic(state, model, reply):
    invoke = model.return_value.bind.return_value.invoke
    if isinstance(reply, Exception):
        invoke.side_effect = reply
    else:
        invoke.return_value = AIMessage(reply)
    assert context.summarize(state) == {}
    invoke.assert_called_once()
    assert state["summary"] == {"issue": "prior"} and len(state["messages"]) == 6


def test_skip_summary(state, model):
    assert context.summarize(dict(state, pending_ticket={"id": "pending"})) == {}
    assert context.summarize(dict(state, final_response=None)) == {}
    assert context.summarize(dict(state, messages=state["messages"][-2:])) == {}
    model.assert_not_called()


@pytest.mark.parametrize(
    "name,payload",
    [
        ("query_ticket", [{"ticket_id": "IT-1"}]),
        ("create_ticket", {"ticket_id": "IT-1"}),
    ],
)
def test_ticket_formats_and_bounded_backlog(state, model, name, payload):
    state["messages"] = add_messages(
        [],
        [
            HumanMessage("旧" * 8100),
            call(name),
            result(payload),
            AIMessage("done"),
            HumanMessage("中" * 8100),
            AIMessage("middle"),
            HumanMessage("latest"),
            AIMessage("final"),
        ],
    )
    update = context.summarize(state)
    assert update["summary"]["ticket_ids"] == ["IT-1"]
    assert add_messages(state["messages"], update["messages"]) == state["messages"][4:]


def test_trim_even_when_remaining_space_is_below_rag_limit(monkeypatch):
    monkeypatch.setattr(context, "_INPUT_LIMIT", 500)
    messages = [
        HumanMessage("VPN"),
        call("search_knowledge"),
        result([{"source_id": "a", "content": "文" * 600}]),
    ]
    assert (
        json.loads(
            context.build_input({"messages": messages}, "system", [])[-1].content
        )
        == []
    )
