import { useState, useEffect, useRef, useCallback } from "react";
import {
  ApiError,
  problem,
  type Conversation,
  type Message,
  type Client,
  type Send,
  type Review,
} from "./api";

type Job = Send | Review;
const empty = {
  id: "",
  title: "IT 智能助手",
  messages: [] as Message[],
  cursor: null as string | null,
};
export function useChat(api: Client) {
  const [thread, set] = useState(empty);
  const [list, update] = useState<Conversation[]>([]);
  const [listError, warn] = useState("");
  const [error, report] = useState("");
  const [retry, save] = useState<Job>();
  const [busy, work] = useState("");
  const [waiting, wait] = useState("");
  const [draft, input] = useState("");
  const version = useRef(0);
  const listVersion = useRef(0);
  const refresh = useCallback(async () => {
    const seq = ++listVersion.current;
    try {
      const rows = await api.conversations();
      if (seq === listVersion.current) {
        update(rows);
        warn("");
      }
    } catch (e) {
      if (seq === listVersion.current) warn(problem(e));
    }
  }, [api]);
  useEffect(() => {
    void refresh();
  }, [refresh]);
  function reset() {
    version.current++;
    set(empty);
    work("");
    report("");
    wait("");
    save(undefined);
    input("");
  }
  async function open(item: Pick<Conversation, "thread_id" | "title">) {
    reset();
    const seq = version.current;
    set({ ...empty, id: item.thread_id, title: item.title });
    work("正在读取会话…");
    try {
      const page = await api.history(item.thread_id);
      if (seq !== version.current) return;
      set((t) => ({ ...t, messages: page.items, cursor: page.next_cursor }));
      if (page.items.at(-1)?.role === "user") wait(item.thread_id);
    } catch (e) {
      if (seq === version.current) report(problem(e));
    } finally {
      if (seq === version.current) work("");
    }
  }
  async function earlier() {
    if (!thread.cursor) return;
    const seq = version.current;
    work("正在读取历史消息…");
    try {
      const page = await api.history(thread.id, thread.cursor);
      if (seq === version.current)
        set((t) => ({
          ...t,
          messages: [...page.items, ...t.messages],
          cursor: page.next_cursor,
        }));
    } catch (e) {
      if (seq === version.current) report(problem(e));
    } finally {
      if (seq === version.current) work("");
    }
  }
  // A recovering turn may leave its original approval card at the end of history.
  useEffect(() => {
    if (!waiting) return;
    let stopped = false,
      timer: number;
    async function poll() {
      try {
        const page = await api.history(waiting);
        if (stopped) return;
        const last = page.items.at(-1);
        if (
          last?.role === "assistant" &&
          last.message_id !== thread.messages.at(-1)?.message_id
        ) {
          set((t) => {
            const known = new Set(t.messages.map((m) => m.message_id));
            return {
              ...t,
              messages: [
                ...t.messages,
                ...page.items.filter((m) => !known.has(m.message_id)),
              ],
            };
          });
          wait("");
          void refresh();
          return;
        }
        timer = window.setTimeout(poll, 4000);
      } catch (e) {
        if (!stopped) {
          wait("");
          report(problem(e));
        }
      }
    }
    timer = window.setTimeout(poll, 2500);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [api, waiting, thread.messages, refresh]);
  async function submit(job: Job, fresh = false) {
    const seq = ++version.current;
    const sending = "message" in job;
    report("");
    save(undefined);
    work(sending ? "正在处理你的问题…" : "正在处理工单…");
    if (sending) {
      input("");
      set((t) => {
        const base = fresh ? empty : t;
        const row: Message = {
          role: "user",
          content: job.message,
          message_id: job.client_message_id,
        };
        return {
          ...base,
          title: base.id ? base.title : job.message.slice(0, 60),
          messages: [...base.messages, row],
        };
      });
    }
    try {
      const result = await api.submit(job);
      void refresh();
      if (seq !== version.current) return;
      const mid = result.message_id;
      if (!mid) {
        // Re-read persisted IDs so a pending first message is not displayed twice.
        const page = await api.history(result.thread_id);
        if (seq !== version.current) return;
        set((t) => ({
          ...t,
          id: result.thread_id,
          messages: page.items,
          cursor: page.next_cursor,
        }));
        const tail = page.items.at(-1);
        if (tail?.role === "user" || (!sending && tail?.payload?.confirmation))
          wait(result.thread_id);
      } else {
        set((t) => ({
          ...t,
          id: result.thread_id,
          messages: [
            ...t.messages,
            {
              role: "assistant",
              message_id: mid,
              content: result.reply || "",
              payload: result,
            },
          ],
        }));
      }
    } catch (e) {
      if (seq !== version.current) return;
      if (sending) {
        input(job.message);
        set((t) => ({
          ...t,
          messages: t.messages.filter(
            (m) => m.message_id !== job.client_message_id,
          ),
        }));
      }
      if (e instanceof ApiError && e.status === 409 && job.thread_id) {
        await open({
          thread_id: job.thread_id,
          title: thread.title,
        });
        if (version.current === seq + 1) {
          report(e.message);
          if (sending) input(job.message);
        }
        return;
      }
      report(problem(e));
      if (!(e instanceof ApiError) || e.status >= 500) save(job);
    } finally {
      if (seq === version.current) work("");
    }
  }
  function send(message: string, fresh = false) {
    const text = message.trim();
    if (!text || busy || waiting) return;
    if (retry && "message" in retry && retry.message === text && !fresh)
      return submit(retry);
    return submit(
      {
        message: text,
        client_message_id: crypto.randomUUID(),
        thread_id: fresh ? undefined : thread.id || undefined,
      },
      fresh,
    );
  }
  const pending = thread.messages.at(-1)?.payload;
  const blocked = !!(busy || waiting);
  return {
    thread,
    list,
    listError,
    error,
    busy,
    waiting,
    blocked,
    draft,
    input,
    reset,
    refresh,
    open,
    earlier,
    send,
    submit,
    retry,
    pending: pending?.confirmation ? pending : undefined,
  };
}
