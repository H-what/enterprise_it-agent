"""Run the desktop browser suite against an isolated FastAPI + PostgreSQL instance."""

import base64
import json
import os
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path
from uuid import uuid4

import uvicorn
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.messages import AIMessage, ToolMessage
from langchain_postgres import PGVector
from psycopg import sql
from sqlalchemy import create_engine

from app.agent import graph
from app.core import db, security
from app.core.config import settings
from app.main import app
from app.rag import retriever
from tests.pdf import mixed_pdf


class DesktopModel:
    """Only replace external inference. The graph and tools run normally."""

    def bind_tools(self, *args, **kwargs):
        return self

    def invoke(self, messages):
        last = messages[-1]
        name, args = "final_answer", {}
        if isinstance(last, ToolMessage):
            tool = messages[-2].tool_calls[0]["name"]
            rows = json.loads(last.content)
            if tool == "search_knowledge":
                args = {
                    "source_ids": [rows[0]["source_id"]],
                    "knowledge_answer": "请确认 VPN 服务器地址。",
                }
            elif tool == "query_ticket":
                args = (
                    {"ticket_ids": [t["ticket_id"] for t in rows]}
                    if rows
                    else {"kind": "not_found"}
                )
        elif "报修" in last.content:
            name = "create_ticket"
            args = {
                "title": "VPN 无法连接",
                "category": "vpn",
                "description": "无法访问内网",
            }
        elif "工单" in last.content:
            name = "query_ticket"
        else:
            name, args = "search_knowledge", {"query": "VPN"}
        return AIMessage(
            content="", tool_calls=[{"id": uuid4().hex, "name": name, "args": args}]
        )


def run():
    schema = "test_desk_" + uuid4().hex
    ident = sql.Identifier(schema)
    password = secrets.token_urlsafe(24)
    settings.jwt_secret = secrets.token_hex(48)
    settings.qwen_api_key = ""
    engine = create_engine(
        settings.pg_connection,
        connect_args={"options": f"-c search_path={schema},public"},
    )

    class LocalStore(PGVector):
        def create_tables_if_not_exists(self):
            # Shadow any existing public tables in the disposable schema.
            self.CollectionStore.__table__.create(engine)
            self.EmbeddingStore.__table__.create(engine)

    with db.connect() as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(ident))
    try:
        db._schema = schema
        db.setup()
        with db.connect() as conn:
            for username, upload, role in (
                ("lin.ran", True, "employee"),
                ("employee", False, "employee"),
                ("requester", False, "employee"),
                ("operator", False, "it"),
                ("manager", False, "admin"),
            ):
                conn.execute(
                    "INSERT INTO users(username,password_hash,can_upload,role) VALUES (%s,%s,%s,%s)",
                    (username, security.passwords.hash(password), upload, role),
                )
        store = LocalStore(
            connection=engine,
            create_extension=False,
            embeddings=DeterministicFakeEmbedding(size=8),
        )
        retriever._get_vector_store = lambda: store
        graph._model = DesktopModel
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(
                uvicorn.Config(app, log_level="warning", access_log=False)
            )
            worker = threading.Thread(
                target=server.run, kwargs={"sockets": [sock]}, daemon=True
            )
            worker.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError("API startup failed")
                subprocess.run(
                    ["node", "node_modules/@playwright/test/cli.js", "test"],
                    cwd=Path(__file__).resolve().parents[2] / "frontend",
                    env={
                        **os.environ,
                        "IT_DESK_BACKEND": f"http://127.0.0.1:{port}",
                        "DESK_TEST_PASSWORD": password,
                        "DESK_PDF": base64.b64encode(mixed_pdf()).decode("ascii"),
                    },
                    check=True,
                )
            finally:
                server.should_exit = True
                worker.join(timeout=10)
    finally:
        engine.dispose()
        db._schema = "public"
        with db.connect() as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(ident))


if __name__ == "__main__":
    run()
