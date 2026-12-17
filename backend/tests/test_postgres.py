"""Opt in via --pg-integration. Every run uses its own schema."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from psycopg import sql

from app.agent import graph
from app.agent.state import AgentContext
from app.core import db, security
from app.core.config import settings
from app.main import app
from app.services import recovery, tickets, turns
from app.services.leases import GuardedSaver, LeaseLost


@pytest.fixture(scope="module")
def isolated(request):
    if not request.config.getoption("--pg-integration"):
        pytest.skip("run with --pg-integration")
    name = "test_agent_" + uuid4().hex
    ident = sql.Identifier(name)
    with db.connect() as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(ident))
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(db, "_schema", name)
            patch.setattr(settings, "jwt_secret", secrets.token_hex(48))
            db.setup()
            yield
    finally:
        with db.connect() as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(ident))


@pytest.fixture
def employee(isolated):
    username = uuid4().hex
    password = secrets.token_urlsafe(20)
    with db.connect() as conn:
        uid = conn.execute(
            "INSERT INTO users(username,password_hash) VALUES (%s,%s) RETURNING user_id",
            (username, security.passwords.hash(password)),
        ).fetchone()["user_id"]
    with TestClient(app) as client:
        token = client.post(
            "/auth/login", json={"username": username, "password": password}
        ).json()["access_token"]
        client.headers["Authorization"] = "Bearer " + token
        yield uid, client


class Script:
    def __init__(self):
        self.actions = []

    def bind_tools(self, *args, **kwargs):
        return self

    def invoke(self, messages):
        name, args = self.actions.pop(0)
        return AIMessage(
            content="", tool_calls=[{"id": uuid4().hex, "name": name, "args": args}]
        )


@pytest.fixture
def model(monkeypatch):
    script = Script()
    monkeypatch.setattr(graph, "_model", lambda: script)
    return script


def prepare(client, model):
    model.actions.append(
        (
            "create_ticket",
            {"title": "VPN", "description": "已切换热点仍无法连接", "category": "vpn"},
        )
    )
    body = {"message": "VPN 连不上，帮我建单", "client_message_id": str(uuid4())}
    draft = client.post("/chat", json=body).json()
    assert draft["status"] == "waiting_confirmation", draft
    assert client.post("/chat", json=body).json() == draft
    assert (
        client.post(
            "/chat", json={"thread_id": draft["thread_id"], "message": "第二条"}
        ).status_code
        == 409
    )
    return {
        "thread_id": draft["thread_id"],
        "turn_id": draft["turn_id"],
        "request_id": draft["confirmation"]["request_id"],
        "action": "approve",
    }


def test_approval(employee, model):
    uid, client = employee
    req = prepare(client, model)
    assert (
        client.post(
            "/chat/confirm", json={**req, "request_id": str(uuid4())}
        ).status_code
        == 409
    )
    model.actions.append(("final_answer", {}))
    result = client.post("/chat/confirm", json=req).json()
    assert result["status"] == "completed", result
    assert len(result["tickets"]) == 1
    other = client.headers["Authorization"]
    with db.connect() as conn:
        uid2 = conn.execute(
            "INSERT INTO users(username,password_hash) VALUES (%s,%s) RETURNING user_id",
            (uuid4().hex, security.passwords.hash(secrets.token_hex(20))),
        ).fetchone()["user_id"]
    client.headers["Authorization"] = "Bearer " + security.create_access_token(uid2)
    assert client.post("/chat/confirm", json=req).status_code == 404
    assert (
        client.get("/conversations/" + req["thread_id"] + "/messages").status_code
        == 404
    )
    assert not tickets.query(
        AgentContext(uid2, "", "", "", 0), result["tickets"][0]["ticket_id"]
    )
    client.headers["Authorization"] = other
    assert client.post("/chat/confirm", json=req).json() == result
    history = client.get("/conversations/" + req["thread_id"] + "/messages").json()
    assert len(history["items"]) == 3
    assert history["items"][-1]["payload"] == result
    req = prepare(client, model)
    assert turns.latest(req["turn_id"])["confirmation"]["duplicates"]
    model.actions.append(("final_answer", {}))
    cancelled = client.post("/chat/confirm", json={**req, "action": "cancel"}).json()
    assert cancelled["tickets"] == []
    with db.connect() as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM it_ticket WHERE requester_id=%s", (uid,)
            ).fetchone()["count"]
            == 1
        )


def test_concurrent_workers(employee):
    uid, client = employee
    tid = client.post("/conversations").json()["thread_id"]
    with ThreadPoolExecutor(2) as pool:
        inputs = [pool.submit(turns.begin, uid, tid, "VPN", None) for _ in range(2)]
        winners = [f.result()[0] for f in inputs if not f.exception()]
        assert len(winners) == 1
        assert [f.exception().status_code for f in inputs if f.exception()] == [409]
        turn = winners[0]
        a = turns.claim(turn)
        with db.connect() as conn:
            conn.execute(
                "UPDATE conversation_turns SET lease_expires_at=now() WHERE turn_id=%s",
                (turn,),
            )
        claims = list(pool.map(turns.claim, [turn, turn]))
        assert sum(bool(c) for c in claims) == 1
    ctx = AgentContext(uid, tid, str(turn), str(a["lease_owner"]), a["lease_version"])
    with db.connect(autocommit=True) as conn, pytest.raises(LeaseLost):
        GuardedSaver(conn, ctx).put_writes(
            {
                "configurable": {
                    "thread_id": tid,
                    "checkpoint_ns": "",
                    "checkpoint_id": "old",
                }
            },
            [("item", 1)],
            "stale",
        )
    with pytest.raises(LeaseLost):
        turns.publish(ctx, {"reply": "stale", "sources": []})


@pytest.mark.parametrize(
    "crash", ["after_commit", "after_response", "before_resume", "after_interrupt"]
)
def test_recovery(employee, model, monkeypatch, crash):
    uid, client = employee
    original = tickets.commit

    def fail(*args, **kwargs):
        raise RuntimeError("simulated crash")

    def crash_commit(*args):
        original(*args)
        fail()

    if crash == "after_interrupt":
        with monkeypatch.context() as m:
            m.setattr(turns, "publish", fail)
            model.actions.append(
                (
                    "create_ticket",
                    {"title": "VPN", "description": "连接失败", "category": "vpn"},
                )
            )
            result = client.post("/chat", json={"message": "建单"}).json()
        recovery.recover_thread(result["thread_id"])
        assert turns.latest(result["turn_id"])["status"] == "waiting_confirmation"
        return
    req = prepare(client, model)
    model.actions.append(("final_answer", {}))
    with monkeypatch.context() as m:
        if crash == "after_commit":
            m.setattr(tickets, "commit", crash_commit)
        elif crash == "after_response":
            m.setattr(turns, "publish", fail)
        else:
            m.setattr(recovery, "_run", fail)
        assert client.post("/chat/confirm", json=req).json()["status"] == "running"
    recovery.recover_thread(req["thread_id"])
    result = turns.latest(req["turn_id"])
    assert result["status"] == "completed", result
    assert len(result["tickets"]) == 1
    with db.connect() as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM it_ticket WHERE requester_id=%s", (uid,)
            ).fetchone()["count"]
            == 1
        )


def test_live(employee, request):
    if not request.config.getoption("--live-qwen"):
        pytest.skip("real model disabled")
    _, client = employee

    def send(text, thread=None):
        result = client.post(
            "/chat", json={"message": text, "thread_id": thread}
        ).json()
        print(result["status"], result["reply"][:65])
        return result

    vpn = send("VPN连接不上怎么办？")
    assert any(s["document"] == "vpn_guide.txt" for s in vpn["sources"])
    draft = send("我换了热点还是不行，请帮我创建工单", vpn["thread_id"])
    assert draft["confirmation"]["category"] == "vpn"
    confirm = {k: draft[k] for k in ("turn_id", "thread_id")}
    confirm.update(request_id=draft["confirmation"]["request_id"], action="approve")
    result = client.post("/chat/confirm", json=confirm).json()
    assert len(result["tickets"]) == 1
    query = send("查询我的 VPN 工单最新状态")
    assert query["tickets"][0]["ticket_id"] == result["tickets"][0]["ticket_id"]
    printer = send("打印机无法打印怎么办？")
    assert any(
        s["document"] == "printer_guide.pdf" and s["page"] == 1
        for s in printer["sources"]
    )


def test_exhausted_then_next_turn(employee, model, monkeypatch):
    uid, client = employee
    req = prepare(client, model)
    with monkeypatch.context() as patch:

        def fail(*args):
            raise RuntimeError("offline")

        patch.setattr(tickets, "commit", fail)
        assert client.post("/chat/confirm", json=req).json()["status"] == "running"
        for _ in range(4):
            recovery.recover_thread(req["thread_id"])
    assert turns.latest(req["turn_id"])["status"] == "failed"
    model.actions.append(("final_answer", {"kind": "greeting"}))
    result = client.post(
        "/chat", json={"thread_id": req["thread_id"], "message": "你好"}
    ).json()
    assert result["status"] == "completed"
    with db.connect() as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM it_ticket WHERE requester_id=%s", (uid,)
            ).fetchone()["count"]
            == 0
        )
