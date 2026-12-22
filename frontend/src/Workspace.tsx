import { useState, useLayoutEffect, useRef, type FormEvent } from "react";
import {
  PanelLeft,
  Plus,
  Ticket,
  ClipboardList,
  BookOpen,
  Search,
  MessageCircle,
  Ellipsis,
  CircleHelp,
  ArrowUp,
  ArrowUpRight,
  Wifi,
  Printer,
  RefreshCw,
  LogOut,
} from "lucide-react";
import {
  type User,
  type Client,
  type Source,
  type UploadResult,
  problem,
} from "./api";
import { useChat } from "./useChat";
import { Bubble } from "./Messages";
import { TicketDesk } from "./TicketDesk";
import { Brand, Modal, Orb } from "./ui";
const prompts = [
  {
    icon: Wifi,
    title: "VPN 连接失败",
    detail: "无法连接到公司内网",
    text: "VPN 提示「无法连接到服务器」，怎么办？",
  },
  {
    icon: Printer,
    title: "打印机故障",
    detail: "打印机脱机，无法打印",
    text: "打印机显示脱机，无法打印，怎么办？",
  },
  {
    icon: Ticket,
    title: "查询工单",
    detail: "查看最近的处理进度",
    text: "请查询我最近的 5 张工单及处理进度。",
  },
];
type Popup =
  "search" | "help" | "account" | "upload" | "mine" | "manage" | Source | null;
type Props = { api: Client; user: User; logout: () => void };
export function Workspace({ api, user, logout }: Props) {
  const chat = useChat(api);
  const { thread, list, blocked, send } = chat;
  const [hidden, hide] = useState(false);
  const [popup, pop] = useState<Popup>(null);
  const [filter, search] = useState("");
  const close = () => pop(null);
  const flow = useRef<HTMLDivElement>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const last = thread.messages.at(-1);
  const home = !thread.id && !last;
  useLayoutEffect(() => {
    const el = flow.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [last?.message_id, thread.id, chat.waiting]);
  async function earlier() {
    const el = flow.current!;
    const before = el.scrollHeight;
    await chat.earlier();
    requestAnimationFrame(() => {
      el.scrollTop += el.scrollHeight - before;
    });
  }
  const composer = (
    <div className="composer">
      <textarea
        aria-label="输入问题"
        ref={area}
        maxLength={50000}
        disabled={blocked}
        placeholder="描述你遇到的 IT 问题…"
        value={chat.draft}
        onChange={(e) => chat.input(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            void send(chat.draft);
          }
        }}
      />
      <div className="row">
        <span className="tag">
          <BookOpen />
          企业知识库
        </span>
        <button
          className="end send primary"
          aria-label="发送"
          disabled={blocked || !chat.draft.trim()}
          onClick={() => send(chat.draft)}
        >
          <ArrowUp />
        </button>
      </div>
    </div>
  );
  const error = chat.error && (
    <div role="alert" className="error">
      {chat.error}
      {chat.retry && (
        <button onClick={() => chat.retry && chat.submit(chat.retry)}>
          重试
        </button>
      )}
    </div>
  );
  function sessions(query: string) {
    const found = list.filter((c) =>
      c.title.toLowerCase().includes(query.toLowerCase().trim()),
    );
    return found.length ? (
      found.map((c) => (
        <button
          key={c.thread_id}
          className={c.thread_id === thread.id ? "active" : ""}
          title={c.title}
          onClick={() => {
            close();
            void chat.open(c);
          }}
        >
          <MessageCircle />
          <span className="truncate">{c.title}</span>
        </button>
      ))
    ) : (
      <small>{query ? "未找到相关会话" : "暂无历史会话"}</small>
    );
  }
  return (
    <>
      {!hidden && (
        <aside>
          <Brand />
          <button
            className="primary"
            onClick={() => {
              chat.reset();
              requestAnimationFrame(() => area.current?.focus());
            }}
          >
            <Plus />
            新建会话
          </button>
          <div className="nav">
            <button onClick={() => pop("mine")}>
              <Ticket />
              我的工单
            </button>
            {(user.role === "it" || user.role === "admin") && (
              <button onClick={() => pop("manage")}>
                <ClipboardList />
                工单管理
              </button>
            )}
            {user.can_upload && (
              <button onClick={() => pop("upload")}>
                <BookOpen />
                上传知识文档
              </button>
            )}
          </div>
          <div className="recent">
            <div className="label">
              历史会话
              <button
                aria-label="搜索历史会话"
                onClick={() => {
                  search("");
                  pop("search");
                }}
              >
                <Search />
              </button>
            </div>
            {chat.listError ? (
              <button onClick={chat.refresh}>
                <RefreshCw />
                重新加载会话
              </button>
            ) : (
              sessions("")
            )}
          </div>
          <div className="account row">
            <span className="avatar">{user.username[0].toUpperCase()}</span>
            <div className="truncate">
              <b>{user.username}</b>
              <br />
              <small>
                {user.role === "admin"
                  ? "管理员"
                  : user.role === "it"
                    ? "IT 运维"
                    : user.can_upload
                      ? "知识库维护员"
                      : "员工"}
              </small>
            </div>
            <button
              className="end"
              aria-label="账号信息"
              onClick={() => pop("account")}
            >
              <Ellipsis />
            </button>
          </div>
        </aside>
      )}
      <main>
        <header>
          <button aria-label="切换侧栏" onClick={() => hide(!hidden)}>
            <PanelLeft />
          </button>
          <b className="truncate">{thread.title}</b>
          {thread.id && (
            <button
              className="end"
              aria-label="刷新会话"
              disabled={!!chat.busy}
              onClick={() =>
                chat.open({
                  thread_id: thread.id,
                  title: thread.title,
                })
              }
            >
              <RefreshCw />
            </button>
          )}
          <button
            className={thread.id ? "" : "end"}
            aria-label="使用帮助"
            onClick={() => pop("help")}
          >
            <CircleHelp />
          </button>
        </header>
        {home ? (
          <section className="home">
            <div className="wrap">
              <Orb />
              <h1>你好，{user.username}</h1>
              <p>有什么 IT 问题需要我帮忙？</p>
              {error}
              {composer}
              <div className="cards">
                {prompts.map(({ icon: Icon, title, detail, text }) => (
                  <button key={title} onClick={() => send(text)}>
                    <div className="row">
                      <span className="symbol">
                        <Icon />
                      </span>
                      <span className="end" />
                      <ArrowUpRight />
                    </div>
                    <b>{title}</b>
                    <small>{detail}</small>
                  </button>
                ))}
              </div>
            </div>
          </section>
        ) : (
          <>
            <div className="flow" ref={flow}>
              <div className="thread">
                {thread.cursor && (
                  <button disabled={blocked} onClick={earlier}>
                    加载更早消息
                  </button>
                )}
                {thread.messages.map((m) => (
                  <Bubble
                    key={m.message_id}
                    message={m}
                    latest={m === last}
                    blocked={blocked}
                    source={pop}
                    review={chat.submit}
                    repair={() =>
                      send("问题仍未解决，请根据本次对话帮我创建报修工单。")
                    }
                  />
                ))}
                {blocked && (
                  <div role="status">
                    {chat.busy || "后台处理中，正在等待结果…"}
                  </div>
                )}
              </div>
            </div>
            <div className="bottom">
              {error}
              {!chat.pending && composer}
            </div>
          </>
        )}
        <footer>AI 生成的内容仅供参考，请勿输入密码或动态验证码</footer>
      </main>
      {popup === "help" && (
        <Modal title="使用帮助" close={close}>
          <p>
            按 Enter 发送，Shift + Enter
            换行。点击回复下方的文件名查看引用片段。
          </p>
          <p>
            提交工单前请核对草稿。等待确认时可以另开会话。在“我的工单”查看最新进展、确认关闭或重新打开。历史聊天卡片保留查询时的状态。
          </p>
        </Modal>
      )}
      {popup === "account" && (
        <Modal title="账号信息" close={close}>
          <p>{user.username}</p>
          <button onClick={logout}>
            <LogOut />
            退出登录
          </button>
        </Modal>
      )}
      {popup === "search" && (
        <Modal title="搜索历史会话" close={close}>
          <input
            aria-label="搜索关键词"
            placeholder="输入关键词"
            value={filter}
            onChange={(e) => search(e.target.value)}
          />
          <div className="find">{sessions(filter)}</div>
        </Modal>
      )}
      {popup === "upload" && <Upload api={api} close={close} />}
      {(popup === "mine" || popup === "manage") && (
        <TicketDesk
          api={api}
          user={user}
          manage={popup === "manage"}
          close={close}
        />
      )}
      {popup && typeof popup === "object" && (
        <Modal title="知识来源" close={close}>
          <p>
            {popup.document}
            {popup.page ? " · 第 " + popup.page + " 页" : ""}
          </p>
          <p className="copy">{popup.content}</p>
        </Modal>
      )}
    </>
  );
}

function Upload({ api, close }: { api: Client; close: () => void }) {
  const [busy, work] = useState(false);
  const [error, report] = useState("");
  const [done, finish] = useState<UploadResult>();
  async function upload(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const file = new FormData(e.currentTarget).get("file");
    if (
      !(file instanceof File) ||
      !file.size ||
      file.size > 10485760 ||
      !/[.](pdf|txt)$/i.test(file.name)
    )
      return report("请选择有效且不超过 10 MiB 的 TXT 或 PDF 文件。");
    report("");
    work(true);
    try {
      finish(await api.upload(file));
    } catch (e) {
      report(problem(e));
    } finally {
      work(false);
    }
  }
  return (
    <Modal title={done ? "上传完成" : "上传知识文档"} close={close}>
      {done ? (
        <div role="status">
          <p>
            {done.filename} 已入库，共 {done.chunks} 个片段。
          </p>
          {done.skipped_pages?.length ? (
            <p>第 {done.skipped_pages.join("、")} 页未提取到文字，已跳过。</p>
          ) : null}
          {done.image_pages?.length ? (
            <p>
              第 {done.image_pages.join("、")} 页含图片，仅收录了可提取的文字。
            </p>
          ) : null}
          {done.skipped_pages?.length || done.image_pages?.length ? (
            <p>如果缺少重要内容，请先做文字识别或补充文字说明，再同名上传。</p>
          ) : null}
        </div>
      ) : (
        <form onSubmit={upload}>
          <p>
            支持 UTF-8 TXT 和未加密的文本型 PDF，最大 10
            MiB。图片中的文字不会自动识别。所有员工均可检索，同名文档将被替换。
          </p>
          <input
            type="file"
            name="file"
            aria-label="选择知识文档"
            required
            disabled={busy}
            accept=".pdf,.txt"
          />
          <p role="alert">{error}</p>
          <button className="primary" disabled={busy}>
            {busy ? "正在解析并入库…" : "确认上传"}
          </button>
        </form>
      )}
    </Modal>
  );
}
