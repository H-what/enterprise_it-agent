"""HTTP 与开户测试，隔离部署配置、数据库和后台服务。"""

import secrets
import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth, conversations, documents
from app.core import security

USER = {"user_id": 7, "username": "employee", "can_upload": False}
SECRET = secrets.token_hex(32)


@pytest.fixture
def db(monkeypatch):
    conn = MagicMock()
    config = SimpleNamespace(settings=SimpleNamespace(jwt_secret=SECRET))
    monkeypatch.setitem(sys.modules, "app.core.config", config)
    monkeypatch.setitem(
        sys.modules, "app.core.db", SimpleNamespace(connect=lambda: conn)
    )
    return conn.__enter__.return_value


@pytest.fixture
def client(db):
    app = FastAPI()
    for module in (auth, conversations, documents):
        app.include_router(module.router)
    return TestClient(app)


@pytest.fixture
def employee(client):
    client.app.dependency_overrides[auth.current_user] = lambda: USER.copy()
    return client


def test_provision_login_and_disable(client, db, monkeypatch):
    password = secrets.token_urlsafe(24)
    monkeypatch.setattr(security, "getpass", lambda prompt: password)
    monkeypatch.setattr(sys, "argv", ["security", USER["username"], "--can-upload"])
    result = db.execute.return_value.fetchone
    result.return_value = {"user_id": 7}
    security.main()
    name, hashed, upload, role = db.execute.call_args.args[1]
    assert role == "employee"
    assert name == USER["username"] and upload and hashed.startswith("$argon2id$")

    credentials = {"username": name, "password": password}
    result.return_value = dict(USER, password_hash=hashed, can_upload=True)
    response = client.post("/auth/login", json=credentials)
    assert response.status_code == 200
    data = response.json()
    assert data["user"] == dict(USER, can_upload=True)
    assert data["token_type"] == "bearer"
    client.headers["Authorization"] = "Bearer " + data["access_token"]
    result.return_value = USER
    assert client.get("/auth/me").json() == USER
    sql, params = db.execute.call_args.args
    assert "is_active" in sql and params == (7,)
    result.return_value = None
    assert client.get("/auth/me").status_code == 401
    assert client.post("/auth/login", json=credentials).status_code == 401
    assert "is_active" in db.execute.call_args.args[0]
    result.return_value = dict(USER, password_hash=hashed)
    credentials["password"] += "x"
    assert client.post("/auth/login", json=credentials).status_code == 401


def test_provision_roles(db, monkeypatch):
    monkeypatch.setattr(security, "getpass", lambda prompt: "a-long-test-password")
    monkeypatch.setattr(sys, "argv", ["security", "worker", "--role", "it"])
    security.main()
    assert db.execute.call_args.args[1][-1] == "it"
    monkeypatch.setattr(sys, "argv", ["security", "worker", "--set-role", "admin"])
    security.main()
    sql, params = db.execute.call_args.args
    assert "UPDATE users SET role" in sql and params == ("admin", "worker")


def test_reject_invalid_tokens(client, db):
    claims = {"sub": "7", "exp": 4102444800}
    tokens = [
        "bad",
        jwt.encode(claims, secrets.token_hex(32)),
        jwt.encode(claims, SECRET, algorithm="HS384"),
        jwt.encode(dict(claims, exp=1), SECRET),
        jwt.encode({"sub": "7"}, SECRET),
        jwt.encode(dict(claims, sub="employee"), SECRET),
    ]
    for token in tokens:
        assert (
            client.get(
                "/auth/me", headers={"Authorization": f"Bearer {token}"}
            ).status_code
            == 401
        )
    assert client.get("/conversations").status_code == 401
    assert client.post("/documents", files={"file": ("a.txt", b"x")}).status_code == 401
    db.execute.assert_not_called()


def test_conversation_owner(employee, db):
    db.execute.return_value.fetchone.return_value = {"title": "VPN"}
    assert employee.post(
        "/conversations", json={"title": " VPN ", "user_id": 8}
    ).json() == {"title": "VPN"}
    thread, owner, title = db.execute.call_args.args[1]
    assert isinstance(thread, UUID) and owner == 7 and title == "VPN"
    db.execute.return_value.fetchall.return_value = []
    assert employee.get("/conversations").json() == []
    sql, params = db.execute.call_args.args
    assert "NOT is_deleted" in sql and params == (7,)


def test_history_ownership_cursor_and_recovery(employee, db, monkeypatch):
    recover = Mock()
    monkeypatch.setitem(
        sys.modules, "app.services.recovery", SimpleNamespace(recover_thread=recover)
    )
    thread = uuid4()
    url = f"/conversations/{thread}/messages"
    db.execute.return_value.fetchone.return_value = None
    assert employee.get(url).status_code == 404
    sql, params = db.execute.call_args.args
    assert "NOT is_deleted" in sql and params == (thread, 7)
    db.execute.assert_called_once()
    recover.assert_not_called()

    now = datetime.now(UTC)
    rows = [{"created_at": now, "message_id": UUID(int=i)} for i in (3, 2, 1)]
    db.execute.return_value.fetchone.return_value = {"owned": 1}
    db.execute.return_value.fetchall.side_effect = [rows, rows[2:]]
    page = employee.get(url, params={"limit": 2}).json()
    recover.assert_called_once_with(str(thread))
    assert [UUID(item["message_id"]).int for item in page["items"]] == [2, 3]
    last = employee.get(url, params={"cursor": page["next_cursor"]}).json()
    sql, params = db.execute.call_args.args
    assert "(created_at, message_id) <" in sql
    assert params == [thread, now, UUID(int=2), 21]
    assert last["next_cursor"] is None
    assert employee.get(url, params={"cursor": "bad"}).status_code == 422
    assert recover.call_count == 2


def test_upload_permission(employee, monkeypatch):
    rag = MagicMock()
    monkeypatch.setitem(sys.modules, "app.rag", rag)
    files = {"file": ("note.txt", b"hello")}
    assert employee.post("/documents", files=files).status_code == 403
    rag.loader.load_document.assert_not_called()
    employee.app.dependency_overrides[auth.current_user] = lambda: dict(
        USER, can_upload=True
    )
    rag.splitter.split_documents.return_value = [MagicMock()]
    rag.retriever.add_documents.return_value = 1
    rag.loader.load_document.side_effect = lambda path: path.read_bytes()
    assert employee.post("/documents", files=files).json() == {
        "filename": "note.txt",
        "chunks": 1,
    }
    rag.splitter.split_documents.assert_called_once_with(b"hello")


@pytest.fixture
def uploader(employee, monkeypatch):
    from app.rag import retriever

    employee.app.dependency_overrides[auth.current_user] = lambda: dict(
        USER, can_upload=True
    )
    save = Mock(return_value=1)
    monkeypatch.setattr(retriever, "add_documents", save)
    return employee, save


@pytest.mark.parametrize(
    "filename,content,status",
    [
        ("../guide.txt", b"x", 400),
        ("guide.txt", b" ", 422),
        ("guide.txt", b"\xff", 422),
        ("guide.txt", b"a\x00b", 422),
        ("guide.pdf", b"not a pdf", 422),
        ("guide.txt", b"x" * 250001, 413),
    ],
)
def test_invalid_document(uploader, filename, content, status):
    client, save = uploader
    assert (
        client.post("/documents", files={"file": (filename, content)}).status_code
        == status
    )
    save.assert_not_called()


def test_upload_limits(uploader, monkeypatch):
    client, save = uploader
    monkeypatch.setattr(documents, "MAX_FILE_BYTES", 8)
    for size in (9, 70000):
        assert (
            client.post(
                "/documents", files={"file": ("vpn.txt", b"x" * size)}
            ).status_code
            == 413
        )
    save.assert_not_called()
    response = client.post("/documents", files={"file": ("vpn.txt", b"abcdefgh")})
    assert response.status_code == 200
    (doc,) = save.call_args.args[0]
    assert doc.metadata["source"] == "vpn.txt" and doc.page_content == "abcdefgh"


def test_pdf_page_and_chunk_limits(uploader, monkeypatch):
    from io import BytesIO

    from pypdf import PdfWriter

    from app.rag import loader

    client, save = uploader
    pdf = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(pdf)
    files = {"file": ("guide.pdf", pdf.getvalue())}
    assert client.post("/documents", files=files).status_code == 422
    monkeypatch.setattr(loader, "MAX_PAGES", 0)
    assert client.post("/documents", files=files).status_code == 413
    monkeypatch.setattr(documents, "MAX_CHUNKS", 1)
    files = {"file": ("guide.txt", b"a" * 1000)}
    assert client.post("/documents", files=files).status_code == 413
    save.assert_not_called()
