import { FileText, Ticket as TicketIcon } from "lucide-react";
import type { Ticket, Message, Review, Source } from "./api";
import logo from "./logo.svg";
export const names: Record<string, string> = {
  vpn: "VPN",
  printer: "打印机",
  software: "软件",
  windows: "Windows",
  account: "账号",
  other: "其他",
  normal: "普通",
  low: "低",
  high: "高",
  open: "待处理",
  in_progress: "处理中",
  resolved: "已解决",
  closed: "已关闭",
};
function Card({ ticket: t }: { ticket: Ticket }) {
  return (
    <div className="panel">
      <div className="row">
        <TicketIcon />
        <b>{t.title}</b>
        <span className="end status">{names[t.status] || t.status}</span>
      </div>
      <small>
        {t.ticket_id} · {names[t.category] || t.category} ·{" "}
        {names[t.priority] || t.priority}优先级
      </small>
      <br />
      <small>更新于 {new Date(t.updated_at).toLocaleString("zh-CN")}</small>
      {t.assignee && <div>处理人 · {t.assignee}</div>}
      {t.resolution && <p className="copy">解决方案 · {t.resolution}</p>}
    </div>
  );
}
type Props = {
  message: Message;
  latest: boolean;
  blocked: boolean;
  source: (s: Source) => void;
  review: (r: Review) => void;
  repair: () => void;
};
export function Bubble({
  message,
  latest,
  blocked,
  source,
  review,
  repair,
}: Props) {
  if (message.role === "user")
    return <div className="me">{message.content}</div>;
  const data = message.payload,
    draft = data?.confirmation;
  function decide(action: Review["action"]) {
    if (draft && data)
      review({
        thread_id: data.thread_id,
        turn_id: data.turn_id,
        request_id: draft.request_id,
        action,
      });
  }
  return (
    <article>
      <div className="row bot">
        <img src={logo} alt="" />
        <b>IT 智能助手</b>
      </div>
      <div className="answer">
        <div className="copy">{message.content}</div>
        {data?.sources?.map((s) => (
          <button key={s.source_id} className="tag" onClick={() => source(s)}>
            <FileText />
            {s.document}
            {s.page ? " · 第 " + s.page + " 页" : ""}
          </button>
        ))}
        {latest &&
          !!data?.sources?.length &&
          !draft &&
          !data?.tickets?.length && (
            <div className="repair">
              <button className="primary" disabled={blocked} onClick={repair}>
                <TicketIcon />
                仍未解决，帮我报修
              </button>
            </div>
          )}
        {draft ? (
          <div className="panel">
            <div className="row">
              <TicketIcon />
              <b>{draft.title}</b>
              <span className="end status">
                {latest ? "待确认" : "历史草稿"}
              </span>
            </div>
            <p>
              类别　{names[draft.category] || draft.category}　优先级　
              {names[draft.priority] || draft.priority}
            </p>
            <p className="copy">描述　{draft.description}</p>
            {!!draft.duplicates?.length && (
              <>
                <strong>以下同类工单尚未关闭，请核对是否重复</strong>
                {draft.duplicates.map((t) => (
                  <Card key={t.ticket_id} ticket={t} />
                ))}
              </>
            )}
            {latest && (
              <div className="row actions">
                <button disabled={blocked} onClick={() => decide("cancel")}>
                  取消
                </button>
                <button
                  className="primary"
                  disabled={blocked}
                  onClick={() => decide("approve")}
                >
                  确认提交
                </button>
              </div>
            )}
          </div>
        ) : (
          data?.tickets?.map((t) => <Card key={t.ticket_id} ticket={t} />)
        )}
      </div>
    </article>
  );
}
