import { useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import logo from "./logo.svg";
export function Brand() {
  return (
    <div className="brand">
      <img src={logo} alt="" />
      IT Desk
    </div>
  );
}
export function Orb() {
  return (
    <svg className="art" aria-hidden viewBox="-85 -60 170 120">
      <defs>
        <linearGradient id="ink" x2="1" y2=".4">
          <stop stopColor="#55bfef" />
          <stop offset=".43" stopColor="#7466ff" />
          <stop offset="1" stopColor="#9742e8" />
        </linearGradient>
      </defs>
      <g fill="none" stroke="url(#ink)" strokeWidth="1.15" opacity=".83">
        {Array.from({ length: 86 }, (_, i) => {
          const t = (i / 86) * Math.PI * 2;
          return (
            <ellipse
              key={i}
              cx={14 * Math.cos(t)}
              cy={12 * Math.sin(t * 2)}
              rx="39"
              ry={22 + 10 * Math.cos(t)}
              transform={"rotate(" + i * 2.1 + ")"}
            />
          );
        })}
      </g>
      <path
        fill="#9471fa"
        d="M60-44q0 9 9 9-9 0-9 9 0-9-9-9 9 0 9-9M-62 15q0 6 6 6-6 0-6 6 0-6-6-6 6 0 6-6"
      />
    </svg>
  );
}
export function Modal({
  title,
  children,
  close,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog ref={ref} aria-labelledby="dialog-title" onCancel={close}>
      <div className="row">
        <h2 id="dialog-title">{title}</h2>
        <button aria-label="关闭" className="end" onClick={close}>
          <X />
        </button>
      </div>
      {children}
    </dialog>
  );
}
