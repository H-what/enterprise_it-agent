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
from app.api.chat import Confirmation
from app.core import db, security
from app.core.config import settings
from app.main import app
from app.services import budget, recovery, tickets, turns
from app.services.leases import GuardedSaver, LeaseLost, check_owner, renew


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


@pytest.fixture
def lifecycle(employee, model):
    uid, client = employee
    req = prepare(client, model)
    model.actions.append(("final_answer", {}))
    ticket = client.post("/chat/confirm", json=req).json()["tickets"][0]
    path = "/tickets/" + ticket["ticket_id"]
    assert client.get(path).status_code == 200
    ids = {"owner": uid}
    with db.connect() as conn:
        for name, role in (
            ("other", "employee"),
            ("tech", "it"),
            ("second", "it"),
            ("boss", "admin"),
        ):
            ids[name] = conn.execute(
                "INSERT INTO users(username,password_hash,role) VALUES (%s,'!',%s) RETURNING user_id",
                (uuid4().hex, role),
            ).fetchone()["user_id"]
    headers = {
        name: {"Authorization": "Bearer " + security.create_access_token(user_id)}
        for name, user_id in ids.items()
    }

    def act(who, action, version, **fields):
        return client.post(
            path + "/actions",
            headers=headers[who],
            json={"action": action, "version": version, **fields},
        )

    return client, path, ids, headers, act


def test_lifecycle(lifecycle):
    client, path, ids, headers, act = lifecycle
    db.setup()
    assert client.get("/auth/me").json()["role"] == "employee"
    assert client.get("/tickets").json()["items"][0]["version"] == 0
    assert client.get("/tickets?scope=pool").status_code == 403
    assert client.get("/tickets?scope=all").status_code == 403
    assert client.get(path, headers=headers["other"]).status_code == 404
    assert client.get("/tickets", headers=headers["tech"]).json()["items"] == []
    assert client.get("/tickets/assignees", headers=headers["tech"]).status_code == 403
    staff = client.get("/tickets/assignees", headers=headers["boss"]).json()
    assert ids["tech"] in {r["user_id"] for r in staff}
    assert ids["owner"] not in {r["user_id"] for r in staff}
    assert act("owner", "claim", 0).status_code == 403
    assert act("owner", "close", 0).status_code == 409
    assert act("tech", "assign", 0, assignee_id=ids["tech"]).status_code == 403
    assert act("boss", "assign", 0, assignee_id=ids["other"]).status_code == 422
    assert act("tech", "claim", 0, status="closed").status_code == 422
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda who: act(who, "claim", 0), ("tech", "second")))
    assert sorted(r.status_code for r in results) == [200, 409]
    winner, loser = ("tech", "second") if results[0].is_success else ("second", "tech")
    assert (
        client.get("/tickets?scope=assigned", headers=headers[winner]).json()["counts"][
            "in_progress"
        ]
        == 1
    )
    assert (
        act("boss", "assign", 1, assignee_id=ids[loser]).json()["assignee_id"]
        == ids[loser]
    )
    assert act(winner, "resolve", 2, text="越权").status_code == 403
    assert act(loser, "resolve", 2, text="   ").status_code == 422
    assert act(loser, "note", 2, text="检查网关").json()["status"] == "in_progress"
    assert act(loser, "resolve", 2, text="页面过期").status_code == 409
    fixed = act(loser, "resolve", 3, text="修改配置").json()
    assert fixed["status"] == "resolved" and fixed["resolved_at"]
    assert act(winner, "close", 4).status_code == 403
    assert act("owner", "reopen", 4).status_code == 422
    reopened = act("owner", "reopen", 4, text="仍然失败").json()
    assert reopened["status"] == "in_progress" and not reopened["resolution"]
    assert act(loser, "resolve", 5, text="重置网关").status_code == 200
    closed = act("owner", "close", 6).json()
    assert closed["status"] == "closed" and closed["closed_at"]
    assert [e["action"] for e in closed["events"]] == [
        "claim",
        "assign",
        "note",
        "resolve",
        "reopen",
        "resolve",
        "close",
    ]
    assert closed["events"][3]["text"] == "修改配置"
    assert act("owner", "reopen", 7, text="迟到").status_code == 409
    assert client.get(path).json() == closed
    assert not client.get("/tickets?status=open").json()["items"]
    ctx = AgentContext(ids["owner"], "", "", "", 0)
    assert not tickets.duplicates(ctx, "vpn")
    card = tickets.query(ctx)[0]
    assert card["resolution"] == "重置网关" and card["assignee"] == closed["assignee"]


def test_lifecycle_inactive(lifecycle):
    client, path, ids, headers, act = lifecycle
    assert act("boss", "assign", 0, assignee_id=ids["tech"]).is_success
    assert act("tech", "resolve", 1, text="更新证书").is_success
    with db.connect() as conn:
        conn.execute(
            "UPDATE users SET is_active=false WHERE user_id=%s", (ids["tech"],)
        )
    assert client.get(path, headers=headers["tech"]).status_code == 401
    reopened = act("owner", "reopen", 2, text="证书仍无效").json()
    assert reopened["status"] == "open" and reopened["assignee_id"] is None
    assert act("boss", "assign", 3, assignee_id=ids["tech"]).status_code == 422


def test_lifecycle_paging_and_revocation(lifecycle):
    client, path, ids, headers, act = lifecycle
    with db.connect() as conn:
        for _ in range(20):
            conn.execute(
                """INSERT INTO it_ticket (request_id,requester_id,thread_id,title,
                   description,category,priority)
                   SELECT %s,requester_id,thread_id,title,description,category,priority
                   FROM it_ticket WHERE ticket_id=%s""",
                (uuid4(), path.split("/")[-1]),
            )
    first = client.get("/tickets").json()
    last = client.get("/tickets?offset=20").json()
    assert first["counts"] == {"open": 21}
    assert len(first["items"]) == 20 and len(last["items"]) == 1
    assert last["items"][0] not in first["items"]
    assert (
        client.get("/tickets?scope=all", headers=headers["tech"]).json()["counts"][
            "open"
        ]
        >= 21
    )
    with db.connect() as conn:
        conn.execute(
            "UPDATE users SET role='employee' WHERE user_id=%s", (ids["tech"],)
        )
    assert client.get("/tickets?scope=all", headers=headers["tech"]).status_code == 403
    assert act("tech", "claim", 0).status_code == 404


def test_lifecycle_history_failure_rolls_back(lifecycle):
    from psycopg.errors import CheckViolation

    client, path, _, _, act = lifecycle
    before = client.get(path).json()
    with db.connect() as conn:
        conn.execute(
            "ALTER TABLE it_ticket_event ADD CONSTRAINT simulate_failure CHECK (false) NOT VALID"
        )
    try:
        with pytest.raises(CheckViolation):
            act("tech", "claim", 0)
        assert client.get(path).json() == before
    finally:
        with db.connect() as conn:
            conn.execute("ALTER TABLE it_ticket_event DROP CONSTRAINT simulate_failure")


def turn_row(turn_id):
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM conversation_turns WHERE turn_id=%s", (turn_id,)
        ).fetchone()


def test_budget_pause_and_resume(employee, model, monkeypatch):
    _, client = employee
    now = [0]
    monkeypatch.setattr(budget, "monotonic", lambda: now[0])
    invoke = model.invoke

    def delayed(messages):
        now[0] += 8
        return invoke(messages)

    monkeypatch.setattr(model, "invoke", delayed)
    req = prepare(client, model)
    assert turn_row(req["turn_id"])["elapsed_ms"] == 8000
    now[0] += 3600
    model.actions.append(("final_answer", {}))
    assert client.post("/chat/confirm", json=req).json()["status"] == "completed"
    assert turn_row(req["turn_id"])["elapsed_ms"] == 16000


@pytest.mark.parametrize("crash", ["after_commit", "before_resume", "after_response"])
def test_budget_recovery(employee, model, monkeypatch, crash):
    uid, client = employee
    req = prepare(client, model)
    turn = req["turn_id"]
    original = tickets.commit

    def fail(*args):
        if crash == "after_commit":
            original(*args)
        raise RuntimeError("offline")

    with monkeypatch.context() as patch:
        if crash == "after_commit":
            patch.setattr(tickets, "commit", fail)
        elif crash == "after_response":
            model.actions.append(("final_answer", {}))
            patch.setattr(turns, "publish", fail)
        else:
            patch.setattr(recovery, "_run", fail)
        assert client.post("/chat/confirm", json=req).json()["status"] == "running"
    assert "elapsed_ms" in turn_row(turn)
    with db.connect() as conn:
        conn.execute(
            "UPDATE conversation_turns SET elapsed_ms=300000 WHERE turn_id=%s", (turn,)
        )
    with monkeypatch.context() as patch:
        patch.setattr(
            recovery, "_run", lambda *_: pytest.fail("replayed exhausted turn")
        )
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(recovery.recover_thread, [req["thread_id"]] * 2))
    result = turns.latest(turn)
    assert turn_row(turn)["retry_count"] == 0
    assert (
        result["status"]
        == {
            "after_commit": "partial",
            "before_resume": "failed",
            "after_response": "completed",
        }[crash]
    )
    assert len(result["tickets"]) == int(crash != "before_resume")
    with db.connect() as conn:
        assert conn.execute(
            "SELECT count(*) FROM it_ticket WHERE requester_id=%s", (uid,)
        ).fetchone()["count"] == len(result["tickets"])
        assert (
            conn.execute(
                "SELECT count(*) FROM messages WHERE turn_id=%s AND role='assistant'",
                (turn,),
            ).fetchone()["count"]
            == 2
        )
    model.actions.append(("final_answer", {"kind": "greeting"}))
    assert (
        client.post(
            "/chat", json={"thread_id": req["thread_id"], "message": "你好"}
        ).json()["status"]
        == "completed"
    )


def test_heartbeat_deadline_and_crash_accounting(employee, monkeypatch):
    uid, _ = employee
    tid, _ = turns.begin(uid, None, "VPN", None)
    now = [0]
    monkeypatch.setattr(budget, "monotonic", lambda: now[0])
    first = recovery._context(turns.claim(tid), budget.TurnBudget(0))
    now[0] = 23
    renew(first)
    assert turn_row(tid)["elapsed_ms"] == 23000
    # A crash leaves the last durable sample. Recovery queue time is not execution time.
    with db.connect() as conn:
        conn.execute(
            "UPDATE conversation_turns SET lease_expires_at=now() WHERE turn_id=%s",
            (tid,),
        )
    now[0] += 3600
    turn = turns.claim(tid)
    second = recovery._context(turn, budget.TurnBudget(turn["elapsed_ms"]))
    assert second.budget.remaining() == 277
    now[0] += 272

    class Stop:
        def wait(self, seconds):
            assert seconds == 5
            now[0] += seconds
            return False

    recovery._heartbeat(second, Stop())
    assert second.budget.cancelled.is_set()
    assert turn_row(tid)["elapsed_ms"] == 300000
    assert turns.claim(tid) is None
    recovery.recover_thread(turn["thread_id"])
    assert "超时" in turns.latest(tid)["reply"]


def test_budget_stops_before_retrieval(employee, model, monkeypatch):
    _, client = employee
    now = [0]
    monkeypatch.setattr(budget, "monotonic", lambda: now[0])
    invoke = model.invoke
    model.actions.append(("search_knowledge", {"query": "VPN"}))

    def late(messages):
        now[0] += 301
        return invoke(messages)

    monkeypatch.setattr(model, "invoke", late)
    monkeypatch.setattr(
        graph.tools, "retrieve", lambda *_: pytest.fail("late retrieval")
    )
    result = client.post("/chat", json={"message": "VPN"}).json()
    assert "超时" in result["reply"]
    assert turn_row(result["turn_id"])["closeout_attempts"] == 1


def test_closeout_waits_for_ticket_transaction(employee, model):
    uid, client = employee
    req = prepare(client, model)
    tid = req["turn_id"]
    ctx = recovery._context(
        turns.claim(tid, confirmation=Confirmation(**req), user=uid)
    )
    with db.connect() as conn:
        check_owner(conn, ctx)
        conn.execute(
            "UPDATE conversation_turns SET elapsed_ms=300000,lease_expires_at=now() WHERE turn_id=%s",
            (tid,),
        )
    # Hold the real row lock past the closeout lock timeout. Never infer "no ticket".
    with db.connect() as conn:
        conn.execute(
            "SELECT 1 FROM conversation_turns WHERE turn_id=%s FOR UPDATE", (tid,)
        )
        conn.execute(
            """INSERT INTO it_ticket(request_id,requester_id,thread_id,title,description,category,priority)
                        VALUES (%s,%s,%s,'VPN','VPN','vpn','normal')""",
            (req["request_id"], uid, req["thread_id"]),
        )
        recovery.recover_thread(req["thread_id"])
        assert turn_row(tid)["closeout_attempts"] == 0
    recovery.recover_thread(req["thread_id"])
    assert len(turns.latest(tid)["tickets"]) == 1


def test_closeout_verification_timeout_and_publish_retry(employee, model, monkeypatch):
    uid, client = employee
    req = prepare(client, model)
    tid = req["turn_id"]
    with db.connect() as conn:
        conn.execute(
            """UPDATE conversation_turns SET elapsed_ms=300000,review_decision='approve',
        status='running',lease_owner=gen_random_uuid(),lease_expires_at=now() WHERE turn_id=%s""",
            (tid,),
        )

    def timeout(*args, **kwargs):
        raise TimeoutError()

    monkeypatch.setattr(recovery, "_verified_ticket", timeout)
    with monkeypatch.context() as patch:
        patch.setattr(turns, "publish", timeout)
        for _ in range(recovery.MAX_CLOSEOUT_ATTEMPTS + 1):
            recovery.recover_thread()
            with db.connect() as conn:
                conn.execute(
                    "UPDATE conversation_turns SET lease_expires_at=now() WHERE turn_id=%s",
                    (tid,),
                )
        assert turn_row(tid)["closeout_attempts"] == recovery.MAX_CLOSEOUT_ATTEMPTS
    recovery.recover_thread(req["thread_id"])
    assert "待核实" in turns.latest(tid)["reply"]
    assert not tickets.query(AgentContext(uid, "", "", "", 0))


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


def test_replace_document(isolated, monkeypatch):
    from threading import Event

    from langchain_core.documents import Document
    from langchain_core.embeddings import DeterministicFakeEmbedding
    from langchain_postgres import PGVector
    from sqlalchemy import create_engine
    from sqlalchemy.exc import IntegrityError

    from app.rag import retriever

    class IsolatedStore(PGVector):
        def create_tables_if_not_exists(self):
            # Force local tables even if public already contains the same names.
            assert db._schema.startswith("test_agent_")
            self.CollectionStore.__table__.create(engine)
            self.EmbeddingStore.__table__.create(engine)

    engine = create_engine(
        settings.pg_connection,
        connect_args={"options": f"-c search_path={db._schema},public"},
    )
    try:
        store = IsolatedStore(
            connection=engine,
            create_extension=False,
            embeddings=DeterministicFakeEmbedding(size=8),
        )
        monkeypatch.setattr(retriever, "_get_vector_store", lambda: store)

        def chunks(*texts):
            return [
                Document(page_content=t, metadata={"source": "vpn.txt"}) for t in texts
            ]

        def contents():
            return sorted(d.page_content for d in retriever.search("vpn", k=20))

        def published():
            with db.connect() as conn:
                return conn.execute(
                    "SELECT current_version, chunk_count FROM knowledge_documents "
                    "WHERE source = 'vpn.txt'"
                ).fetchone()

        store.add_documents(chunks("old", "tail"), ids=["vpn.txt:0", "vpn.txt:1"])
        retriever.add_documents(
            [Document(page_content="other", metadata={"source": "other.txt"})]
        )
        assert retriever.add_documents(chunks("new")) == 1
        assert contents() == ["new", "other"]

        with db.connect() as conn:
            conn.execute(
                "ALTER TABLE langchain_pg_embedding ADD CHECK (document <> 'broken')"
            )
        with pytest.raises(IntegrityError):
            retriever.add_documents(chunks("broken"))
        assert contents() == ["new", "other"]

        # A slow embedding call cannot replace a newer successful publication.
        started, release = Event(), Event()
        embed = DeterministicFakeEmbedding.embed_documents

        def delayed(self, texts):
            if texts[0] == "slow":
                started.set()
                assert release.wait(15)
            if texts[0] == "failed":
                raise TimeoutError
            return embed(self, texts)

        monkeypatch.setattr(DeterministicFakeEmbedding, "embed_documents", delayed)
        with ThreadPoolExecutor(1) as pool:
            slow = pool.submit(retriever.add_documents, chunks("slow", "tail"))
            try:
                assert started.wait(5)
                assert retriever.add_documents(chunks("fast")) == 1
            finally:
                release.set()
            with pytest.raises(retriever.VersionConflict):
                slow.result()
        assert contents() == ["fast", "other"]
        before = published()
        assert before["chunk_count"] == 1

        # A failed newer upload must not fence out an earlier valid upload.
        pending = retriever.reserve_version()
        with pytest.raises(TimeoutError):
            retriever.add_documents(chunks("failed"))
        with pytest.raises(IntegrityError):
            retriever.add_documents(chunks("broken"))
        assert published() == before
        assert contents() == ["fast", "other"]
        assert retriever.add_documents(chunks("a1", "a2"), version=pending) == 2
        assert pending > before["current_version"]
        assert published() == {"current_version": pending, "chunk_count": 2}
        with pytest.raises(retriever.VersionConflict):
            retriever.add_documents(chunks("duplicate"), version=pending)
        assert contents() == ["a1", "a2", "other"]

        # Competing writers may acquire the lock in either order. The highest
        # successful version wins and cannot leave any earlier trailing chunks.
        older, newer = retriever.reserve_version(), retriever.reserve_version()
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(
                retriever.add_documents, chunks("first", "tail"), version=older
            )
            second = pool.submit(retriever.add_documents, chunks("last"), version=newer)
            assert second.result() == 1
            if first.exception() is None:
                assert first.result() == 2
            else:
                assert isinstance(first.exception(), retriever.VersionConflict)
        assert contents() == ["last", "other"]
        assert published() == {"current_version": newer, "chunk_count": 1}
    finally:
        engine.dispose()
