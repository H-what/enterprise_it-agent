# 企业 IT 知识库与智能工单 Agent

后端使用 Python 3.13、FastAPI、LangGraph、通义千问和 PostgreSQL + pgvector。当前演示入口为 FastAPI 的 /docs，Streamlit 仍处于占位阶段。

## 本地启动

先启动 pgvector-db，确保项目库 it_agent 已启用 vector 扩展。以下命令从仓库根目录执行。

```powershell
cd backend
uv sync --locked
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

在 backend/.env 配置 PG_HOST、PG_PORT、PG_USER、PG_PASSWORD、PG_DATABASE、QWEN_API_KEY 和 JWT_SECRET。为每个部署生成独立随机签名密钥，所有 Worker 使用同一份。首次部署可用 uv run python -c "import secrets; print(secrets.token_urlsafe(48))" 在本地生成。保管好该值，避免提交。

```powershell
uv run python -m app.core.db
uv run python -m app.core.security demo --can-upload
uv run python -m uvicorn app.main:app --reload
```

建表命令可重复运行。开户时在终端交互输入至少 12 个字符的密码，普通员工开户省略 --can-upload。再次启动已有环境只需最后一行。

## 验证流程

1. 打开 http://127.0.0.1:8000/docs，POST /auth/login 发送 {"username":"demo","password":"本地设置的密码"}。在 Authorize 中填写返回的 access_token。令牌 30 分钟后过期，重新登录即可恢复本人会话。
2. 授权员工通过 POST /documents 上传 documents 下的 TXT、文本型 PDF。GET /health 仅表明服务有响应。
3. POST /chat 发送 {"message":"VPN 连不上怎么办？"}，首次省略 thread_id 自动创建会话。后续携带返回的 thread_id。可附加 UUID client_message_id，同次发送重试复用该值，新消息换新值。
4. 同一会话发送“换热点还是不行，帮我建单”。等待确认时读取 confirmation 中的草稿、重复候选及 request_id。当前会话的新消息收到 409，可以另开会话。
5. POST /chat/confirm 提交 {"thread_id":"原会话 UUID","turn_id":"原轮次 UUID","request_id":"草稿 UUID","action":"approve"}，取消使用 cancel。确认成功后从 tickets 读取实际工单号。后续可以按编号或类别查本人最近 5 张工单。
6. GET /conversations 列出会话，GET /conversations/{thread_id}/messages 读取消息和卡片，使用 next_cursor 翻页。处理中可稍后刷新。后台每 60 秒扫描一次过期租约，打开会话也触发检查。

## 测试

```powershell
uv run python -m pytest -q
uv run python -m pytest -q --pg-integration
uv run python -m pytest tests/test_postgres.py -k live --pg-integration --live-qwen
uv run python -m ruff check app tests
```

集成测试需要在项目库内创建及清理独立测试 schema 的权限。第三条还会调用真实模型并产生费用，依赖已入库的 vpn_guide.txt 和 printer_guide.pdf。升级 langgraph-checkpoint-postgres 后需复测 GuardedSaver 的事务保护和旧执行者写入拦截。
