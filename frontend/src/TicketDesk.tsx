import { useEffect, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Inbox,
  RefreshCw,
  Ticket,
} from "lucide-react";
import {
  problem,
  type Assignee,
  type Client,
  type Scope,
  type TicketAction,
  type TicketDetail,
  type TicketPage,
  type TicketRow,
  type User,
} from "./api";
import { names } from "./Messages";
import { Modal } from "./ui";
import "./ticket.css";

type Props = { api: Client; user: User; manage: boolean; close: () => void };
type Status = TicketRow["status"];
const scopes = { pool: "待接单", assigned: "我的处理", all: "全部工单" };
const states: Status[] = ["open", "in_progress", "resolved", "closed"];
const actions = {
  claim: "接单",
  assign: "派单",
  note: "记录进展",
  resolve: "提交解决方案",
  close: "确认关闭",
  reopen: "重新打开",
};
const date = (value: string) =>
  new Date(value).toLocaleString("zh-CN", { hour12: false });

function Badge({ status }: { status: Status }) {
  return <span className={"status " + status}>{names[status]}</span>;
}

export function TicketDesk({ api, user, manage, close }: Props) {
  const [scope, setScope] = useState<Scope>(manage ? "pool" : "mine");
  const [status, filter] = useState<Status | "">("");
  const [offset, page] = useState(0);
  const [list, setList] = useState<TicketPage>();
  const [selected, select] = useState("");
  const [detail, setDetail] = useState<TicketDetail>();
  const [revision, refresh] = useState(0);
  const [detailRevision, refreshDetail] = useState(0);
  const [listError, reportList] = useState("");
  const [error, report] = useState("");
  const [saving, save] = useState(false);

  useEffect(() => {
    let current = true;
    reportList("");
    setList(undefined);
    api
      .tickets(scope, status, offset)
      .then((data) => {
        if (!current) return;
        if (!data.items.length && offset) page(0);
        else setList(data);
      })
      .catch((e) => {
        if (current) reportList(problem(e));
      });
    return () => {
      current = false;
    };
  }, [api, scope, status, offset, revision]);

  useEffect(() => {
    let current = true;
    setDetail(undefined);
    report("");
    if (selected)
      api
        .ticket(selected)
        .then((data) => {
          if (current) setDetail(data);
        })
        .catch((e) => {
          if (current) report(problem(e));
        });
    return () => {
      current = false;
    };
  }, [api, selected, detailRevision]);

  function change(next: Scope, state: Status | "" = "", start = 0) {
    setScope(next);
    filter(state);
    page(start);
    select("");
  }
  async function act(body: TicketAction) {
    if (!detail || saving) return;
    save(true);
    report("");
    try {
      const result = await api.act(detail, body);
      setDetail(result);
      refresh((v) => v + 1);
    } catch (e) {
      report(problem(e));
    } finally {
      save(false);
    }
  }
  const total = Object.values(list?.counts ?? {}).reduce((a, b) => a + b, 0);
  const count = status ? (list?.counts[status] ?? 0) : total;
  return (
    <Modal title={manage ? "工单管理" : "我的工单"} close={close}>
      <div className="ticket-desk">
        <div className="row ticket-tabs">
          {manage ? (
            (Object.keys(scopes) as (keyof typeof scopes)[]).map((key) => (
              <button
                key={key}
                disabled={saving}
                aria-pressed={scope === key}
                onClick={() => change(key)}
              >
                {scopes[key]}
              </button>
            ))
          ) : (
            <small>查看最新进度，问题解决后请确认关闭。</small>
          )}
          <button
            className="end"
            disabled={saving}
            onClick={() => {
              refresh((v) => v + 1);
              refreshDetail((v) => v + 1);
            }}
            aria-label="刷新工单"
          >
            <RefreshCw />
            刷新
          </button>
        </div>
        <div className="ticket-grid">
          <div className="ticket-queue">
            {(scope === "all" || scope === "mine") && (
              <div className="ticket-filters">
                {(["", ...states] as const).map((s) => (
                  <button
                    key={s}
                    disabled={saving}
                    aria-pressed={status === s}
                    onClick={() => change(scope, s)}
                  >
                    {s ? names[s] : "全部"}{" "}
                    <b>{!list ? "–" : s ? (list.counts[s] ?? 0) : total}</b>
                  </button>
                ))}
              </div>
            )}
            <div className="ticket-list">
              {listError ? (
                <p role="alert">{listError}</p>
              ) : !list ? (
                <p>正在加载工单…</p>
              ) : list.items.length === 0 ? (
                <div className="ticket-empty">
                  <Inbox />
                  暂无符合条件的工单
                </div>
              ) : (
                list.items.map((t) => (
                  <button
                    key={t.ticket_id}
                    disabled={saving}
                    aria-pressed={selected === t.ticket_id}
                    onClick={() => select(t.ticket_id)}
                  >
                    <span className="row">
                      <small>{t.ticket_id}</small>
                      <small>{names[t.category]}</small>
                      <Badge status={t.status} />
                    </span>
                    <b className="truncate">{t.title}</b>
                    <small className="truncate">
                      {t.requester} · {t.assignee ?? "未接单"} ·{" "}
                      {date(t.updated_at)}
                    </small>
                  </button>
                ))
              )}
            </div>
            {list && (
              <div className="row ticket-pages">
                <small>共 {count} 张</small>
                <button
                  className="end"
                  aria-label="上一页"
                  disabled={saving || !offset}
                  onClick={() => change(scope, status, offset - 20)}
                >
                  <ChevronLeft />
                </button>
                {Math.floor(offset / 20) + 1} /{" "}
                {Math.max(1, Math.ceil(count / 20))}
                <button
                  aria-label="下一页"
                  disabled={saving || offset + 20 >= count}
                  onClick={() => change(scope, status, offset + 20)}
                >
                  <ChevronRight />
                </button>
              </div>
            )}
          </div>
          <div className="ticket-detail" key={selected}>
            {error && <div role="alert">{error}</div>}
            {!selected ? (
              <div className="ticket-empty">
                <Ticket />
                选择工单，查看详情与处理记录
              </div>
            ) : detail?.ticket_id === selected ? (
              <Details
                key={detail.version}
                ticket={detail}
                api={api}
                user={user}
                manage={manage}
                disabled={saving}
                act={act}
              />
            ) : (
              !error && <p>正在加载详情…</p>
            )}
          </div>
        </div>
      </div>
    </Modal>
  );
}

type DetailProps = Omit<Props, "close"> & {
  ticket: TicketDetail;
  disabled: boolean;
  act: (body: TicketAction) => void;
};
function Details({ ticket: t, api, user, manage, disabled, act }: DetailProps) {
  const [text, write] = useState("");
  const [staff, setStaff] = useState<Assignee[]>([]);
  const [target, choose] = useState("");
  const [error, report] = useState("");
  const assign =
    manage &&
    user.role === "admin" &&
    ["open", "in_progress"].includes(t.status);
  const process =
    manage && t.status === "in_progress" && t.assignee_id === user.user_id;
  const review =
    !manage && t.status === "resolved" && t.requester_id === user.user_id;
  useEffect(() => {
    if (assign)
      api
        .assignees()
        .then(setStaff)
        .catch((e) => report(problem(e)));
  }, [api, assign]);
  return (
    <>
      <div className="row">
        <b>{t.ticket_id}</b>
        <Badge status={t.status} />
      </div>
      <h3>{t.title}</h3>
      <small>
        {names[t.category]} · {names[t.priority]}优先级 · 申请人 {t.requester} ·
        处理人 {t.assignee ?? "未接单"}
      </small>
      <p className="copy">{t.description}</p>
      {t.resolution && (
        <div className="ticket-solution copy">
          <b>解决方案</b>
          {t.resolution}
        </div>
      )}
      {manage && t.status === "open" && (
        <button
          className="primary"
          disabled={disabled}
          onClick={() => act({ action: "claim" })}
        >
          接单
        </button>
      )}
      {assign && (
        <div className="row assign">
          <select
            disabled={disabled}
            value={target}
            aria-label="指派给"
            onChange={(e) => choose(e.target.value)}
          >
            <option value="">选择处理人</option>
            {staff
              .filter((s) => s.user_id !== t.assignee_id)
              .map((s) => (
                <option key={s.user_id} value={s.user_id}>
                  {s.username}
                </option>
              ))}
          </select>
          <button
            disabled={disabled || !target}
            onClick={() =>
              act({ action: "assign", assignee_id: Number(target) })
            }
          >
            {t.assignee_id ? "确认改派" : "确认派单"}
          </button>
        </div>
      )}
      {error && <div role="alert">{error}</div>}
      {(process || review) && (
        <div className="ticket-editor">
          <textarea
            disabled={disabled}
            maxLength={2000}
            value={text}
            onChange={(e) => write(e.target.value)}
            aria-label={review ? "重开原因" : "处理说明"}
            placeholder={
              review
                ? "问题仍未解决？请填写重开原因"
                : "填写进展或解决方案，申请人可见"
            }
          />
          <div className="row">
            {review ? (
              <>
                <button
                  disabled={disabled || !text.trim()}
                  onClick={() => act({ action: "reopen", text })}
                >
                  重新打开
                </button>
                <button
                  className="primary end"
                  disabled={disabled || !!text.trim()}
                  onClick={() => act({ action: "close" })}
                >
                  确认关闭
                </button>
              </>
            ) : (
              <>
                <button
                  disabled={disabled || !text.trim()}
                  onClick={() => act({ action: "note", text })}
                >
                  记录进展
                </button>
                <button
                  className="primary end"
                  disabled={disabled || !text.trim()}
                  onClick={() => act({ action: "resolve", text })}
                >
                  提交解决方案
                </button>
              </>
            )}
          </div>
        </div>
      )}
      {t.status === "resolved" && manage && <p>等待申请人确认</p>}
      <h4>处理记录</h4>
      <ol className="ticket-history">
        {t.events
          .slice()
          .reverse()
          .map((e) => (
            <li key={e.version}>
              <b>
                {e.action === "assign"
                  ? "派单给 " + e.assignee
                  : actions[e.action]}
              </b>
              <small>
                {e.actor} · {date(e.created_at)} · {names[e.to_status]}
              </small>
              {e.text && <div className="copy">{e.text}</div>}
            </li>
          ))}
        <li>
          <b>提交工单</b>
          <small>
            {t.requester} · {date(t.created_at)}
          </small>
        </li>
      </ol>
    </>
  );
}
