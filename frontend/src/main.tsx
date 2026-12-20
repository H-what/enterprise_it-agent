import { useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { Eye, EyeOff, LockKeyhole, ShieldCheck, UserRound } from "lucide-react";
import {
  client,
  login,
  ApiError,
  problem,
  type User,
  type Client,
} from "./api";
import { Brand, Modal } from "./ui";
import { Workspace } from "./Workspace";
import art from "./login.svg";
import "./style.css";

type Session = { api: Client; user: User };
function Login({
  notice,
  onLogin,
}: {
  notice: string;
  onLogin: (session: Session) => void;
}) {
  const [visible, show] = useState(false);
  const [help, setHelp] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(notice);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    setBusy(true);
    setError("");
    try {
      const { user, access_token } = await login(
        String(data.get("username")).trim(),
        String(data.get("password")),
      );
      sessionStorage.setItem("it-token", access_token);
      onLogin({ api: client(access_token), user });
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 401
          ? "账号或密码错误，请重新输入。"
          : problem(e),
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <div id="entry">
      <div className="scene">
        <Brand />
        <div className="figure">
          <img src={art} alt="" />
          <h2>你的企业 IT 助手</h2>
          <p>查找知识、排查故障、跟进工单</p>
        </div>
      </div>
      <div className="formside">
        <form onSubmit={submit}>
          <h1>欢迎回来</h1>
          <p>使用员工账号登录 IT Desk</p>
          <label htmlFor="username">员工账号</label>
          <div className="field">
            <UserRound />
            <input
              id="username"
              name="username"
              autoComplete="username"
              maxLength={128}
              placeholder="请输入员工账号"
              required
            />
          </div>
          <label htmlFor="password">密码</label>
          <div className="field">
            <LockKeyhole />
            <input
              id="password"
              name="password"
              autoComplete="current-password"
              type={visible ? "text" : "password"}
              maxLength={1024}
              placeholder="请输入密码"
              required
            />
            <button
              type="button"
              aria-label={visible ? "隐藏密码" : "显示密码"}
              onClick={() => show(!visible)}
            >
              {visible ? <EyeOff /> : <Eye />}
            </button>
          </div>
          <div role="alert">{error}</div>
          <button disabled={busy} className="enter primary">
            {busy ? "登录中…" : "登录"}
          </button>
          <button
            className="helpme"
            type="button"
            onClick={() => setHelp(true)}
          >
            无法登录？
          </button>
        </form>
        <div className="row hintline">
          <ShieldCheck />
          仅限本企业员工使用
        </div>
      </div>
      {help && (
        <Modal title="登录帮助" close={() => setHelp(false)}>
          <p>
            请使用 IT 服务台开通的员工账号。如需开通账号或重置密码，请联系公司
            IT 服务台。
          </p>
        </Modal>
      )}
    </div>
  );
}
function App() {
  const [session, set] = useState<Session>();
  const [loading, load] = useState(!!sessionStorage.getItem("it-token"));
  const [notice, notify] = useState("");
  function logout(message = "") {
    sessionStorage.removeItem("it-token");
    set(undefined);
    notify(message);
    load(false);
  }
  useEffect(() => {
    const expire = () => logout("登录已过期，请重新登录。");
    window.addEventListener("session-expired", expire);
    const token = sessionStorage.getItem("it-token");
    if (token) {
      const api = client(token);
      api
        .me()
        .then((user) => set({ api, user }))
        .catch((e) => {
          if (!(e instanceof ApiError && e.status === 401)) notify(problem(e));
        })
        .finally(() => load(false));
    }
    return () => window.removeEventListener("session-expired", expire);
  }, []);
  if (loading) return <div className="loading">正在恢复登录…</div>;
  return session ? (
    <Workspace {...session} logout={() => logout()} />
  ) : (
    <Login notice={notice} onLogin={set} />
  );
}
createRoot(document.getElementById("root")!).render(<App />);
