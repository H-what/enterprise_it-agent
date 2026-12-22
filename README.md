# 企业 IT 知识库与智能工单 Agent

后端使用 Python 3.13、FastAPI、LangGraph、通义千问和 PostgreSQL + pgvector。桌面端使用 React、TypeScript 和 Vite。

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

建表命令可重复运行。升级已有环境时先备份，运行 `uv run python -m app.core.db`，再启动新版服务。命令补齐轮次预算字段、用户角色、工单处理字段及事件表，保留已有工单。存量账号默认是普通员工，知识库上传权限保持不变。开户时在终端交互输入至少 12 个字符的密码，普通员工开户省略 --can-upload。

### 配置工单处理人员

在 backend 目录执行。按实际账号选择新建或调整角色，至少配置一名处理人员。角色配置只开放给具有数据库访问权限的部署人员。

```powershell
# 新建运维和管理员账号
uv run python -m app.core.security it01 --role it
uv run python -m app.core.security supervisor --role admin

# 已有账号只改角色，保留密码和上传权限
uv run python -m app.core.security demo --set-role it
# 恢复普通员工角色
uv run python -m app.core.security demo --set-role employee
```

变更角色后刷新页面更新入口。服务端每次请求重新检查角色。撤销处理权限前，建议先由管理员改派其在办工单。

| 入口 | 用法 |
| --- | --- |
| 我的工单 | 查看本人提交的全部工单和进展。已解决时可确认关闭，也可填写原因重新打开 |
| 工单管理 → 待接单 | 运维和管理员可接单，管理员还可选择处理人派单。包含升级前的待处理工单 |
| 工单管理 → 我的处理 | 处理人填写公开进展或提交解决方案。处理说明和历史方案对申请人可见，请勿填写密码等敏感信息 |
| 工单管理 → 全部工单 | 按状态筛选、查看数量和处理记录。管理员可以改派处理中的工单 |

工单从待处理进入处理中，提交解决方案后等待申请人验收。重新打开时交回原处理人，若其已失去处理资格则回到待接单。确认关闭后不能再修改。如遇并发操作或网络中断，先刷新工单核实状态。

参见[需求分析](docs/ticket-requirements.md)及[详细设计和接口契约](docs/superpowers/specs/2026-12-21-ticket-lifecycle-design.md)。

## 桌面工作台

启动后端后，从仓库根目录打开第二个终端。前端使用 Node.js 24 和 pnpm 11 开发验证。

```powershell
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

打开 http://localhost:5173 并使用上一步开通的员工账号登录。访问令牌保存在当前标签页的 sessionStorage 中，退出时清除。发送首条消息时由后端创建会话。“我的工单”和“工单管理”直接读取数据库，无需模型。首页“查询工单”和聊天查询由 Agent 查询本人最近工单，可能产生模型费用。历史消息保留当时的快照。上传入口仅对具有上传权限的员工显示。

开发和预览服务器将 /api/ 前缀去除后转发至 http://127.0.0.1:8000，可在启动前设置 IT_DESK_BACKEND 覆盖目标。执行 pnpm run build 生成 frontend/dist。部署时在 HTTPS 站点根目录托管这些文件，将 /api/ 按同样规则反向代理给 FastAPI。代理应允许超过 10 MiB 的表单请求和至少 330 秒的响应等待。浏览器需支持 crypto.randomUUID，开发请使用 localhost 或 127.0.0.1。

### 浏览器联调

后端依赖和数据库就绪后，在 frontend 运行 pnpm run test:e2e。该命令构建前端，启动临时 API 和本地预览服务，在 Edge 无头浏览器内操作页面。预览测试使用 127.0.0.1:4178，API 使用本地随机端口。需要数据库建 schema 的权限、public 中的 vector 扩展和已安装的 Microsoft Edge。安装了 Chrome 时可以设置 DESK_BROWSER=chrome。

测试在独立 schema 内创建临时账号和向量表，运行真实鉴权、LangGraph、检索、工单与会话读写，结束时删除该 schema。对话模型和 Embedding 使用固定的本地测试实现，不调用付费服务。截图位于 frontend/test-results。

## 执行超时与恢复

每轮共享 300 秒软预算。每 20 秒续租并保存累计耗时，暂停、结束和可控异常时补记。等待确认或等待恢复调度不计时。突然断电可能漏记最后一段耗时。已发出的阻塞调用无法由心跳线程强制终止。

预算耗尽或恢复次数用完后，服务只核实和发布结果。优先补发同轮已保存的最终回复，否则按员工、会话和原申请编号核实已批准的工单。出现“待核实”请联系 IT，避免重复提交。收尾单独领取 20 秒租约，单条 SQL 超时 4 秒，锁等待上限 1.5 秒。收尾领取累计达到 3 次后停止自动扫描该轮，打开会话读取消息仍可触发收尾重试。

## 验证流程

1. 打开 http://127.0.0.1:8000/docs，POST /auth/login 发送 {"username":"demo","password":"本地设置的密码"}。在 Authorize 中填写返回的 access_token。令牌 30 分钟后过期，重新登录即可恢复本人会话。
2. 授权员工通过 POST /documents 上传 documents 下的 TXT、文本型 PDF。GET /health 仅表明服务有响应。
3. POST /chat 发送 {"message":"VPN 连不上怎么办？"}，首次省略 thread_id 自动创建会话。后续携带返回的 thread_id。可附加 UUID client_message_id，同次发送重试复用该值，新消息换新值。
4. 同一会话发送“换热点还是不行，帮我建单”。等待确认时读取 confirmation 中的草稿、重复候选及 request_id。当前会话的新消息收到 409，可以另开会话。
5. POST /chat/confirm 提交 {"thread_id":"原会话 UUID","turn_id":"原轮次 UUID","request_id":"草稿 UUID","action":"approve"}，取消使用 cancel。确认成功后从 tickets 读取实际工单号。后续可以按编号或类别查本人最近 5 张工单。
6. GET /conversations 列出会话，GET /conversations/{thread_id}/messages 读取消息和卡片，使用 next_cursor 翻页。处理中可稍后刷新。后台每 60 秒扫描一次过期租约，打开会话也触发检查。

## 知识库更新

当前知识库由所有员工共享。只有具有上传权限的员工可写入，同名文件会替换整份文档，请用不同文件名区分不同资料。上传通过基础校验后由 PostgreSQL 分配版本号。对同一集合中的同名文件，成功写入的最高版本生效。较早的任务迟到会收到 409。较新的任务失败时，之前的有效任务仍可写入。历史消息和引用不会被改写。

升级前排空旧版上传请求、备份数据库并执行 `uv run python -m app.core.db`。新增 `document_version_seq` 和 `knowledge_documents`，序号允许跳号。已有向量可直接检索，下一次成功重传时自动建立版本记录并清理旧片段。详见[上传与并发更新设计](docs/knowledge-ingestion.md)。

每次上传一个 UTF-8 TXT 或以 `%PDF-` 开头的未加密文本型 PDF。文件上限为 10 MiB，整个请求额外允许 64 KiB 的表单开销。PDF 最多 200 页，提取文本最多 25 万字符，切片最多 500 个。超限返回 413，无法解析或没有有效文本返回 422。解析仍在 API 进程内执行，页数和字符数限制无法约束单页解压时的内存峰值。

上传成功返回 `filename` 和 `chunks`。PDF 的 `skipped_pages` 列出无文字的页码（含空白页），`image_pages` 列出提取到文字且检测到内联图片或直接引用图片的页码。两项从 1 开始编号，空列表省略。当前只收录文本层，复杂嵌套图像可能无法标记。请核对截图中的配置参数，必要时先做文字识别或补充说明再上传。

升级 langchain-postgres 后请运行带 --pg-integration 的测试，确认向量表映射、同名替换、并发写入和失败回滚仍可用。向量测试使用独立 schema 和本地模拟向量，依赖 public 中已安装的 vector 扩展。

## 测试

```powershell
uv run python -m pytest -q
uv run python -m pytest -q --pg-integration
uv run python -m pytest tests/test_postgres.py -k live --pg-integration --live-qwen
uv run python -m ruff check app tests
```

集成测试需要在项目库内创建及清理独立测试 schema 的权限。第三条还会调用真实模型并产生费用，依赖已入库的 vpn_guide.txt 和 printer_guide.pdf。升级 langgraph-checkpoint-postgres 后需复测 GuardedSaver 的事务保护和旧执行者写入拦截。
