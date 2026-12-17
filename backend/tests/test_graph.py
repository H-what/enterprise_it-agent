import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agent import context, graph, tools
from app.agent.state import AgentContext

CARD = {"ticket_id": "IT-42", "status": "open", "updated_at": "2026-12-17T00:00:00Z"}
CONFIG = {"configurable": {"thread_id": "thread"}}


def action(name="final_answer", cid="final", **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": cid}])


def create(cid="C7"):
    return action(
        "create_ticket", cid, title="VPN", description="连接失败", category="vpn"
    )


@pytest.fixture
def run(monkeypatch):
    api = SimpleNamespace(
        query=Mock(return_value=[CARD]),
        duplicates=Mock(return_value=[CARD]),
        commit=Mock(return_value=CARD),
    )
    monkeypatch.setitem(sys.modules, "app.services.tickets", api)
    model = Mock()
    model.bind_tools.return_value = model
    monkeypatch.setattr(graph, "_model", lambda: model)
    monkeypatch.setattr(context, "summarize", lambda state: {})
    compiled = graph.build_graph(InMemorySaver())

    def invoke(*outputs, turn="u1", resume=None):
        model.invoke.side_effect = outputs
        data = (
            Command(resume=resume)
            if resume
            else {"turn_id": turn, "messages": [HumanMessage("VPN")]}
        )
        return compiled.invoke(
            data,
            CONFIG,
            context=AgentContext(1, "thread", turn, "worker", 1),
            durability="sync",
        )

    invoke.api = api
    invoke.model = model
    invoke.graph = compiled
    return invoke


@pytest.mark.parametrize("decision", ["approve", "cancel"])
def test_review(run, decision):
    paused = run(create())
    draft = paused["__interrupt__"][0].value
    assert json.loads(json.dumps(draft)) == paused["pending_ticket"]
    assert draft["duplicates"] == [CARD] and draft["priority"] == "normal"
    run.api.commit.assert_not_called()
    state = run(
        create("again"),
        action(),
        resume={"action": decision, "request_id": draft["request_id"]},
    )
    assert state["pending_ticket"] is None
    assert state["tool_call_count"] == 1 and state["llm_call_count"] == 3
    assert state["final_response"]["status"] == "completed"
    assert [
        m.tool_call_id for m in state["messages"] if isinstance(m, ToolMessage)
    ] == ["C7", "again", "final"]
    if decision == "approve":
        run.api.commit.assert_called_once_with(
            AgentContext(1, "thread", "u1", "worker", 1), draft
        )
        assert state["final_response"]["tickets"] == [CARD]
    else:
        run.api.commit.assert_not_called()
        assert "取消" in state["final_response"]["reply"]


def test_stale_confirmation(run):
    run(create())
    with pytest.raises(ValueError):
        run(resume={"action": "approve", "request_id": "stale"})
    run.api.commit.assert_not_called()


def test_combined_and_new_turn(run, monkeypatch):
    source = {
        "source_id": "C9-1",
        "document": "vpn.pdf",
        "page": 1,
        "content": "检查地址",
    }
    monkeypatch.setattr(
        tools, "retrieve", lambda q, cid: [source, {**source, "source_id": "C9-2"}]
    )
    answer = action(
        ticket_ids=["IT-42"], knowledge_answer="检查地址", source_ids=["C9-1"]
    )
    state = run(
        action("query_ticket", "C8", ticket_id="IT-42"),
        action("search_knowledge", "C9", query="VPN"),
        answer,
    )
    assert state["final_response"]["tickets"] == [CARD]
    assert state["final_response"]["sources"] == [source]
    assert "open" in state["final_response"]["reply"]
    second = run(answer, answer, answer, turn="u2")
    assert second["llm_call_count"] == 3 and second["final_answer_retry_count"] == 2
    assert second["final_response"]["status"] == "partial"
    assert (
        second["final_response"]["tickets"] == second["final_response"]["sources"] == []
    )


def test_protocol(run):
    batch = AIMessage(
        content="",
        tool_calls=create().tool_calls + action("query_ticket", "Q").tool_calls,
    )
    state = run(batch, create(None), action("unknown"), action(kind="clarify"))
    assert state["tool_call_count"] == 0
    assert state["llm_call_count"] == 4
    assert [
        m.tool_call_id for m in state["messages"] if isinstance(m, ToolMessage)
    ] == ["C7", "Q", "final", "final"]
    run.api.duplicates.assert_not_called()
    run.api.query.assert_not_called()


def test_limits(run):
    state = run(
        *(action("query_ticket", str(i)) for i in range(7)),
        action(ticket_ids=["IT-42"]),
    )
    assert state["llm_call_count"] == 8 and state["tool_call_count"] == 5
    assert run.api.query.call_count == 5
    assert state["final_response"]["status"] == "completed"
    assert run.model.bind_tools.call_args.args[0] == [tools.final_answer]


def test_failure_and_fallback(run):
    state = run(action("query_ticket"), *[TimeoutError()] * 7)
    assert state["final_response"]["tickets"] == [CARD]
    assert state["final_response"]["status"] == "partial"
    partial = graph.fallback({"messages": [create()]})
    assert partial["messages"][0].tool_call_id == "C7"
    assert partial["messages"][-1].content == partial["final_response"]["reply"]


def test_unconfirmed_write_replay(run):
    draft = run(create())["pending_ticket"]
    run.api.commit.side_effect = [TimeoutError(), CARD]
    with pytest.raises(TimeoutError):
        run(resume={"action": "approve", "request_id": draft["request_id"]})
    snapshot = run.graph.get_state(CONFIG)
    assert snapshot.next == ("commit_ticket",)
    assert snapshot.values["pending_ticket"] == draft
    run.model.invoke.side_effect = [action()]
    result = run.graph.invoke(
        None,
        CONFIG,
        context=AgentContext(1, "thread", "u1", "new", 2),
        durability="sync",
    )
    assert result["final_response"]["tickets"] == [CARD]
    assert [call.args[1] for call in run.api.commit.call_args_list] == [draft, draft]


def test_failed_refresh_retains_evidence(run):
    run.api.query.side_effect = [[CARD], TimeoutError()]
    state = run(
        action("query_ticket", "q1"),
        action("query_ticket", "q2"),
        action(ticket_ids=["IT-42"]),
    )
    assert state["final_response"]["status"] == "partial"
    assert "失败" in state["final_response"]["reply"]
    assert state["final_response"]["tickets"] == [CARD]


def test_empty_result_and_malformed_input(run):
    run.api.query.return_value = []
    state = run(
        action("create_ticket", "bad", title=" "),
        action("query_ticket", "q"),
        action(kind="not_found"),
    )
    assert state["tool_call_count"] == 1
    run.api.duplicates.assert_not_called()
    assert "未找到" in state["final_response"]["reply"]


def test_reject_fabricated_ticket_and_sources(run, monkeypatch):
    monkeypatch.setattr(
        tools, "retrieve", lambda q, cid: [{"source_id": "s-1", "content": "VPN"}]
    )
    state = run(
        action("search_knowledge", "s", query="VPN"),
        action(knowledge_answer="已创建工单 IT-42", source_ids=["s-1"]),
        action(knowledge_answer="VPN", source_ids=["fake"]),
        action(kind="clarify"),
    )
    assert state["final_answer_retry_count"] == 2
    assert "IT-42" not in state["final_response"]["reply"]
    assert state["final_response"]["sources"] == []


def test_qwen_tool_request(monkeypatch):
    import httpx2

    settings = SimpleNamespace(
        qwen_api_key="fake",
        qwen_chat_model="qwen-plus",
        qwen_base_url="https://offline.invalid/v1",
    )
    monkeypatch.setitem(
        sys.modules, "app.core.config", SimpleNamespace(settings=settings)
    )

    def respond(client, request, **kwargs):
        body = json.loads(request.content)
        assert request.url.path == "/v1/chat/completions"
        assert body["enable_thinking"] is False
        assert body["parallel_tool_calls"] is False
        assert [entry["function"]["name"] for entry in body["tools"]] == list(
            tools.SCHEMAS
        )
        call = {
            "id": "C1",
            "type": "function",
            "function": {"name": "final_answer", "arguments": '{"kind":"greeting"}'},
        }
        message = {"role": "assistant", "content": "", "tool_calls": [call]}
        return httpx2.Response(
            200,
            request=request,
            json={
                "id": "chatcmpl-fake",
                "model": "qwen-plus",
                "object": "chat.completion",
                "created": 1,
                "choices": [
                    {"index": 0, "finish_reason": "tool_calls", "message": message}
                ],
            },
        )

    client = graph._model()
    assert isinstance(client.root_client._client, httpx2.Client)
    monkeypatch.setattr(httpx2.Client, "send", respond)
    model = client.bind_tools(tools.TOOLS, parallel_tool_calls=False)
    message = model.invoke([HumanMessage("你好")])
    assert message.tool_calls[0]["args"] == {"kind": "greeting"}
