import { useCallback, useEffect, useRef, useState } from "react";

export interface ToastAction {
  label: string;
  onClick: () => void | Promise<void>;
}

export interface Toast {
  id: number;
  text: string;
  kind: "info" | "error";
  action?: ToastAction;
}

/**
 * 一時通知の共通状態。`notify` で追加し、通常は3.5秒、操作付きは8秒後に自動で消える。
 * 表示は `<ToastStack toasts={toasts} />` を描画する。
 */
export function useToasts() {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const idRef = useRef(0);
  const timersRef = useRef<Map<number, number>>(new Map());

  const dismiss = useCallback((id: number) => {
    const timer = timersRef.current.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((toast) => toast.id !== id));
  }, []);

  const notify = useCallback(
    (text: string, kind: "info" | "error" = "info", action?: ToastAction) => {
      const id = ++idRef.current;
      setToasts((prev) => [...prev, { id, text, kind, action }]);
      const timer = window.setTimeout(
        () => {
          setToasts((prev) => prev.filter((toast) => toast.id !== id));
          timersRef.current.delete(id);
        },
        action ? 8000 : 3500,
      );
      timersRef.current.set(id, timer);
    },
    [],
  );

  useEffect(() => {
    return () => {
      timersRef.current.forEach((timer) => window.clearTimeout(timer));
      timersRef.current.clear();
    };
  }, []);

  return { toasts, notify, dismiss };
}

export function ToastStack({
  toasts,
  onDismiss,
}: {
  toasts: Toast[];
  onDismiss?: (id: number) => void;
}) {
  const [pendingId, setPendingId] = useState<number | null>(null);
  return (
    <div
      role="status"
      aria-live="polite"
      className="pointer-events-none fixed bottom-4 right-4 z-[60] flex flex-col gap-2"
    >
      {toasts.map((t) => (
        <div
          key={t.id}
          className={`pointer-events-auto flex items-center gap-3 rounded px-4 py-2 text-sm text-white shadow ${
            t.kind === "error" ? "bg-rose-600" : "bg-slate-900"
          }`}
        >
          <span>{t.text}</span>
          {t.action ? (
            <button
              type="button"
              disabled={pendingId === t.id}
              className="shrink-0 cursor-pointer rounded bg-white/15 px-2 py-0.5 text-xs font-medium hover:bg-white/25 disabled:cursor-not-allowed disabled:opacity-50"
              onClick={async () => {
                if (!t.action) return;
                setPendingId(t.id);
                try {
                  await t.action.onClick();
                  onDismiss?.(t.id);
                } catch {
                  // Keep the toast so the action can be retried. The caller is
                  // responsible for surfacing the failure.
                } finally {
                  setPendingId(null);
                }
              }}
            >
              {t.action.label}
            </button>
          ) : null}
        </div>
      ))}
    </div>
  );
}
