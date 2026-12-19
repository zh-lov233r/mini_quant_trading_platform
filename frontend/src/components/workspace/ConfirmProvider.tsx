import surface from "./ConfirmProvider.module.css";
import { createContext, useContext, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useRouter } from "next/router";
import { useI18n } from "@/i18n/provider";
import { WorkspaceConfirmDialog } from "./WorkspaceDialog";

type Confirm = (message: string) => Promise<boolean>;
const ConfirmContext = createContext<Confirm | null>(null);

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const { locale } = useI18n();
  const router = useRouter();
  const [message, setMessage] = useState<string | null>(null);
  const pending = useRef<((answer: boolean) => void) | null>(null);
  const finish = (answer: boolean) => {
    pending.current?.(answer);
    pending.current = null;
    setMessage(null);
  };
  useEffect(() => {
    const cancel = () => finish(false);
    router.events.on("routeChangeStart", cancel);
    return () => { router.events.off("routeChangeStart", cancel); pending.current?.(false); };
  }, [router.events]);
  const confirm: Confirm = (text) => {
    // A second click must not replace an outstanding user's decision.
    if (pending.current) return Promise.resolve(false);
    return new Promise(resolve => { pending.current = resolve; setMessage(text); });
  };
  return <ConfirmContext.Provider value={confirm}>{children}<WorkspaceConfirmDialog
    open={message !== null} title={locale === "zh-CN" ? "确认操作" : "Confirm action"}
    layer="var(--layer-confirm)" confirmLabel={locale === "zh-CN" ? "确认继续" : "Confirm and continue"}
    cancelLabel={locale === "zh-CN" ? "取消" : "Cancel"}
    onConfirm={() => finish(true)} onOpenChange={open => { if (!open) finish(false); }}
  ><span className={surface.surface1}>{message}</span></WorkspaceConfirmDialog></ConfirmContext.Provider>;
}
export function useWorkspaceConfirm(): Confirm {
  const confirm = useContext(ConfirmContext);
  if (!confirm) throw new Error("useWorkspaceConfirm requires ConfirmProvider");
  return confirm;
}
