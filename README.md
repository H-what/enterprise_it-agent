# 企业 IT 知识库与智能工单 Agent

基于大语言模型的企业 IT 智能助手：内部知识库问答 + 工单查询/创建，通过 RAG 与 Agent 工具调用打通完整业务链路。

## 技术栈

Python 3.13 · uv · FastAPI · LangGraph · LangChain · Chroma · SQLite · Streamlit · Pytest · Ruff

## 目录结构

```
enterprise-agent/
├── backend/                 # FastAPI + LangGraph Agent 后端
│   ├── app/
│   │   ├── main.py          # 应用入口
│   │   ├── api/             # chat / health / documents / tickets
│   │   ├── agent/           # LangGraph 工作流（后续阶段）
│   │   ├── rag/             # 文档解析、切片、Embedding、检索（后续阶段）
│   │   ├── services/        # 外部服务封装
│   │   ├── models/          # 数据结构
│   │   └── core/            # config、logging
│   ├── tests/
│   ├── pyproject.toml
│   └── .env.example
├── frontend/                # Streamlit 界面（后续阶段）
├── documents/               # 测试知识文档
└── README.md
```

## 快速开始

1. 安装 [uv](https://docs.astral.sh/uv/)
2. 同步依赖：`cd backend && uv sync`
3. 配置密钥：复制 `backend/.env.example` 为 `backend/.env`，填入 `QWEN_API_KEY`
4. 启动后端：`cd backend && uv run python -m uvicorn app.main:app --reload`
5. 验证：`curl http://127.0.0.1:8000/health` → `{"status":"ok"}`

## 环境注意事项（重要）

本机开启了 Windows 的 **Smart App Control**，会拦截未签名的 `.exe`（如 `uvicorn.exe`、`pytest.exe`、`ruff.exe`）。因此：

- **一律用 `python -m <模块>` 方式运行**，不要直接调用 `.exe` 入口：
  - 启动：`uv run python -m uvicorn app.main:app --reload`
  - 测试：`uv run python -m pytest`
  - 检查：`uv run python -m ruff check .`
- **Python 用 3.13**（`.python-version` 已锁定）：3.12 的 venv 启动器会被 SAC 拦截；3.14 太新、部分库未适配。

## 当前进度

- [x] 项目初始化、FastAPI 骨架、`/health`、`/chat`
- [ ] RAG 知识库（文档解析 / 切片 / Embedding / 检索）
- [ ] LangGraph Agent 工作流
- [ ] 工单工具（查询 / 创建）
- [ ] Streamlit 前端
