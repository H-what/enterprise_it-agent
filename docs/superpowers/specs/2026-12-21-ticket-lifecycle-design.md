# 工单处理详细设计

对应 [需求分析](../../ticket-requirements.md)。沿用员工提交、人工确认和 request_id 去重。FastAPI 增加独立工单路由，处理服务负责权限、状态转换与事务，React 复用登录态和对话框。LangGraph 不持有派单或处置权限。

## 身份、可见范围与操作

users.role 枚举 employee、it、admin，默认 employee。开户命令支持 --role，已有账号通过同一命令的 --set-role 变更，须有部署端数据库访问权。登录和 /auth/me 返回角色，每次请求从数据库读取有效用户。上传权限仍由 can_upload 判定。员工只能看自己的工单，运维和管理员可查所有工单，但对话和个人视图仍按本人过滤。

| 动作 | 前置条件 | 结果 |
| --- | --- | --- |
| claim | it 或 admin，open | 当前用户接单，转 in_progress |
| assign | admin，open 或 in_progress | 指定有效 it 或 admin，转 in_progress，可改派，拒绝重复指派 |
| note | in_progress，当前处理人且仍有处理权限 | 追加公开进展，状态不变 |
| resolve | 同 note | 保存方案和解决时间，转 resolved 等待验收 |
| reopen | resolved，申请人 | 记录原因，清空当前方案和解决时间，转 in_progress 交原处理人。处理人失效时退回 open |
| close | resolved，申请人 | 记录关闭时间，转 closed 终态 |

申请人身份与处理身份按动作分别判断。处理人账号失效时管理员可在全部工单中改派。旧的无负责人处理中工单也走改派。沿用 open、in_progress 的查重语义。

## 数据模型和一致性

- 使用现有 db.setup 事务做增量 DDL，重复执行安全。it_ticket 增加 assignee_id 外键、resolution、resolved_at、closed_at 和 version（从 0 开始）。按申请人、状态、处理人及更新时间建列表索引。保留原状态和编号。
- it_ticket_event 保存 ticket_id、递增版本、actor_id、action、前后状态、动作后的负责人、公开说明和时间，主键为工单号加版本。首条提交信息从原工单的申请人及创建时间展示，不回填猜测的历史。事件仅追加，重开后旧方案仍可追溯。
- 写入在一个有超时限制的事务内按编号 SELECT FOR UPDATE，校验可见性、版本、动作和目标用户有效性，更新主表、更新时间与版本，插入事件，再返回最新详情。失败回滚。详情读取保证主表和历史一致。并发抢单、重复点击、迟到的旧页面请求只允许匹配当前版本的操作成功，响应丢失时刷新核实。

## HTTP 契约

均需 Bearer 登录，前端沿用 /api 代理。

| 方法和路径 | 输入及返回 |
| --- | --- |
| GET /tickets | scope 为 mine（默认）、pool（待接）、assigned（我的处理中）或 all，后三者限 IT 和管理员。可按 status 筛选，offset 从 0 开始，每页 20 条。返回 items 和按当前范围汇总的 counts，先按更新时间再按编号倒序 |
| GET /tickets/assignees | 管理员获取可指派的有效账号 user_id 和 username |
| GET /tickets/{ticket_id} | 工单摘要、申请人和处理人、描述、当前方案、创建及状态时间、version、按版本升序的 events。不返回聊天内容、令牌或申请 UUID |
| POST /tickets/{ticket_id}/actions | 提交 action、version；assign 必须传 assignee_id，note、resolve、reopen 必须传 text（去掉首尾空白后 1 至 2000 字），拒绝额外字段。返回新详情 |

未登录 401，角色或动作权限不足 403，不存在或不在可见范围 404，版本或状态冲突 409，参数无效 422。冲突后重新加载再决定，不自动重发写请求。

## 交互与 Agent

侧栏“我的工单”打开个人列表，无需调用模型。首页“查询工单”和自然语言查询保留最近五张的语义，卡片展示处理人和方案。只给模型原有摘要字段，方案从数据库直达卡片。历史消息保持快照，实时详情以工单入口为准。

“工单管理”仅对 it、admin 展示，默认待接单，可切换我的处理和全部工单。列表提供数量、状态、翻页、刷新、空态和错误反馈。详情展示工单描述、处理人、时间线和适用的操作。输入框提示公开可见，写入中禁用重复操作，成功后刷新，保留详情供核对。员工在个人详情确认关闭或填写原因重开。对话草稿在切换时保留。

## 验证与上线

1. 用独立 PostgreSQL schema 测试原有建单、角色隔离、抢单、改派、进展、退回再解决、验收、无效输入、旧版本和历史一致性。重复执行初始化检查存量兼容。
2. 构建 TypeScript 前端，使用本地模拟模型、真实 HTTP 和数据库进行浏览器多账号联调，覆盖原有会话、上传和查询。
3. 部署前备份数据库，先运行 db.setup，再升级服务及前端，显式配置处理账号。回滚应用时保留新增字段与事件表，旧应用不会写入处理操作。
