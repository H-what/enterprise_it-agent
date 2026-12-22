export interface User {
  user_id: number;
  username: string;
  can_upload: boolean;
  role: "employee" | "it" | "admin";
}
export interface Conversation {
  thread_id: string;
  title: string;
  updated_at: string;
}
export interface Source {
  source_id: string;
  document: string;
  page: number | null;
  content: string;
}
export interface Ticket {
  ticket_id: string;
  title: string;
  category: string;
  priority: string;
  status: "open" | "in_progress" | "resolved" | "closed";
  assignee?: string | null;
  resolution?: string | null;
  updated_at: string;
}
export type Scope = "mine" | "pool" | "assigned" | "all";
export interface TicketRow extends Ticket {
  version: number;
  requester: string;
  requester_id: number;
  assignee_id: number | null;
  created_at: string;
}
export type TicketPage = {
  items: TicketRow[];
  counts: Partial<Record<Ticket["status"], number>>;
};
export type TicketAction =
  | { action: "claim" | "close" }
  | { action: "assign"; assignee_id: number }
  | { action: "note" | "resolve" | "reopen"; text: string };
export interface TicketDetail extends TicketRow {
  description: string;
  events: {
    version: number;
    action: TicketAction["action"];
    actor: string;
    assignee: string | null;
    text: string | null;
    created_at: string;
    to_status: Ticket["status"];
  }[];
}
export type Assignee = Pick<User, "username" | "user_id">;
export interface Draft extends Pick<Ticket, "category" | "priority" | "title"> {
  request_id: string;
  description: string;
  duplicates: Ticket[];
}
export interface Answer {
  thread_id: string;
  turn_id: string;
  message_id?: string;
  reply?: string;
  status: string;
  confirmation?: Draft;
  sources: Source[];
  tickets: Ticket[];
}
export interface Message {
  message_id: string;
  role: "user" | "assistant";
  content: string;
  payload?: Answer | null;
}
export interface Page {
  items: Message[];
  next_cursor: string | null;
}
export type Send = {
  message: string;
  thread_id?: string;
  client_message_id: string;
};
export type UploadResult = {
  filename: string;
  chunks: number;
  skipped_pages?: number[];
  image_pages?: number[];
};
export type Review = {
  thread_id: string;
  turn_id: string;
  request_id: string;
  action: "approve" | "cancel";
};
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
export function problem(e: unknown) {
  return e instanceof ApiError
    ? e.message
    : "无法连接服务，请检查网络或后端状态。";
}

async function request<T>(
  path: string,
  token?: string,
  body?: unknown,
): Promise<T> {
  const headers = new Headers();
  if (token) headers.set("Authorization", "Bearer " + token);
  const form = body instanceof FormData;
  if (body && !form) headers.set("Content-Type", "application/json");
  const response = await fetch("/api" + path, {
    method: body ? "POST" : "GET",
    headers,
    body: form ? body : JSON.stringify(body),
    cache: "no-store",
    signal: AbortSignal.timeout(body ? 330000 : 20000),
  });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    if (
      response.status === 401 &&
      token &&
      token === sessionStorage.getItem("it-token")
    )
      window.dispatchEvent(new Event("session-expired"));
    const message = typeof detail === "string" ? detail : detail?.message;
    throw new ApiError(
      response.status,
      response.status >= 500
        ? "服务暂时不可用，请稍后重试。"
        : message || "请求未完成，请检查输入后重试。",
    );
  }
  return response.json();
}
export const login = (username: string, password: string) =>
  request<{ user: User; access_token: string }>("/auth/login", undefined, {
    username,
    password,
  });
export function client(token: string) {
  return {
    me: () => request<User>("/auth/me", token),
    tickets: (scope: Scope, status: Ticket["status"] | "", offset: number) => {
      const query = new URLSearchParams({ scope, offset: String(offset) });
      if (status) query.set("status", status);
      return request<TicketPage>("/tickets?" + query, token);
    },
    assignees: () => request<Assignee[]>("/tickets/assignees", token),
    ticket: (id: string) =>
      request<TicketDetail>("/tickets/" + encodeURIComponent(id), token),
    act: (ticket: TicketRow, body: TicketAction) =>
      request<TicketDetail>(
        "/tickets/" + encodeURIComponent(ticket.ticket_id) + "/actions",
        token,
        { ...body, version: ticket.version },
      ),
    conversations: () => request<Conversation[]>("/conversations", token),
    history: (id: string, cursor?: string) =>
      request<Page>(
        "/conversations/" +
          encodeURIComponent(id) +
          "/messages" +
          (cursor ? "?cursor=" + encodeURIComponent(cursor) : ""),
        token,
      ),
    submit: (body: Send | Review) =>
      request<Answer>(
        "action" in body ? "/chat/confirm" : "/chat",
        token,
        body,
      ),
    upload: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return request<UploadResult>("/documents", token, form);
    },
  };
}
export type Client = ReturnType<typeof client>;
