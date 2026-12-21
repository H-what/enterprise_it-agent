# 工单处理实施计划

按[详细设计](../specs/2026-12-21-ticket-lifecycle-design.md)分两次交付，使用原有依赖和测试工具。只在独立测试 schema 中验证写操作。

## 后端和数据

- [x] 在 backend/tests/test_auth.py 验证开户默认 employee 和显式授权。在 backend/tests/test_postgres.py 用 prepare 和 /chat/confirm 创建真实工单，断言员工只见本人、抢单结果为 [200, 409]、改派后旧处理人收到 403、关闭后版本不再增加。
- [x] 在 backend 执行 `.venv/Scripts/python.exe -m pytest --pg-integration -k "lifecycle or provision"`，确认缺少角色或路由时测试失败。
- [x] 修改 app/core/schema.sql、app/core/security.py、app/api/auth.py，增加角色和增量迁移。新增 app/api/tickets.py 与 app/services/desk.py，app/main.py 挂载四个接口。写入按工单加行锁、检查 version、执行设计表中的动作、同事务追加历史。
- [x] 修改 app/services/tickets.py 和 app/agent/graph.py，将处理人和方案留在查询证据中，在发送给模型前移除。运行 `.venv/Scripts/python.exe -m pytest --pg-integration -q`，通过后提交后端。

## 工作台及联调

- [x] 修改 backend/tests/desktop.py 添加隔离账号，用 frontend/tests/desktop.spec.ts 验证自然语言查询和跨身份处理。运行 `pnpm run build` 和后端 `.venv/Scripts/python.exe -m tests.desktop` 验证旧页面缺少处理入口。
- [x] 在 frontend/src/api.ts 定义列表、详情、处理请求，在 Workspace.tsx、Messages.tsx 和新增 TicketDesk.tsx、ticket.css 实现按角色导航、状态筛选、时间线、操作和冲突反馈。
- [x] 更新 README.md 的迁移及授权命令，重新构建、运行浏览器联调、检查截图和 git diff --check，通过后提交。

## 本地验证记录

- 在临时 schema 导入 0f59e09 的原表结构并插入旧工单与上传账号。连续运行两次 db.setup 后，编号、待处理状态及上传权限保持不变，旧账号默认 employee。
- PostgreSQL 集成与单元测试共通过 63 项，跳过 1 项需要真实模型的测试。覆盖分页、并发抢单、角色撤销、无效处理人、旧版本冲突、历史记录写入失败时回滚。
- 前端生产构建、Ruff 和 Prettier 检查通过。Edge 联调 4 项通过，使用独立 schema 和本地模型替身。管理员、运维、申请人分别登录，验证派单、过期页面抢单失败、记录进展、提交方案、退回、再解决、确认关闭和 Agent 回查。
