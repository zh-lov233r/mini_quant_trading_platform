import * as Dialog from "radix-ui/dialog";
import Link from "next/link";
import { useRouter } from "next/router";
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";

import styles from "./WorkspaceDialog.module.css";

export interface WorkspaceDialogProps {
  triggerLabel?: string;
  title: string;
  layer?: number;
  description?: string;
  children: ReactNode;
  footer?: ReactNode;
  size?: "summary" | "form" | "wide";
  triggerTone?: "default" | "primary";
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

interface WorkspaceConfirmDialogProps {
  open: boolean;
  title: string;
  layer?: number;
  description?: string;
  confirmLabel: string;
  cancelLabel: string;
  confirming?: boolean;
  children: ReactNode;
  onConfirm: () => void;
  onOpenChange: (open: boolean) => void;
}

export function WorkspaceDialog({
  triggerLabel,
  title,
  layer,
  description,
  children,
  footer,
  size = "summary",
  triggerTone = "default",
  open: controlledOpen,
  onOpenChange,
}: WorkspaceDialogProps) {
  const router = useRouter();
  const [internalOpen, setInternalOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const open = controlledOpen ?? internalOpen;
  const setOpen = (next: boolean) => {
    if (controlledOpen == null) setInternalOpen(next);
    onOpenChange?.(next);
  };

  useEffect(() => {
    setOpen(false);
    // Closing on navigation is intentional; callers keep form values in page state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [router.asPath]);

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      {triggerLabel ? (
        <Dialog.Trigger asChild>
          <button ref={triggerRef} type="button" className={`${styles.trigger} ${triggerTone === "primary" ? styles.triggerPrimary : ""}`}>
            {triggerLabel}
          </button>
        </Dialog.Trigger>
      ) : null}
      <Dialog.Portal>
        <Dialog.Overlay className={styles.overlay} style={layer === undefined ? undefined : { zIndex: layer }} />
        <Dialog.Content
          style={layer === undefined ? undefined : { zIndex: layer + 1 }}
          className={`${styles.content} ${size === "wide" ? styles.wide : size === "form" ? styles.form : styles.summary}`}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            if (document.activeElement instanceof HTMLElement) returnFocusRef.current = document.activeElement;
            closeRef.current?.focus();
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            const target = triggerRef.current || returnFocusRef.current;
            if (target?.isConnected) target.focus();
          }}
        >
          <header className={styles.header}>
            <div>
              <Dialog.Title className={styles.dialogTitle}>{title}</Dialog.Title>
              {description ? <Dialog.Description className={styles.description}>{description}</Dialog.Description> : null}
            </div>
            <Dialog.Close asChild>
              <button ref={closeRef} type="button" className={styles.close} aria-label="Close">×</button>
            </Dialog.Close>
          </header>
          <div className={styles.body}>{children}</div>
          {footer ? <footer className={styles.footer}>{footer}</footer> : null}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function WorkspaceConfirmDialog({
  open,
  layer,
  title,
  description,
  confirmLabel,
  cancelLabel,
  confirming = false,
  children,
  onConfirm,
  onOpenChange,
}: WorkspaceConfirmDialogProps) {
  return (
    <WorkspaceDialog
      layer={layer}
      open={open}
      onOpenChange={(next) => {
        if (!confirming) onOpenChange(next);
      }}
      title={title}
      description={description}
      footer={(
        <>
          <button type="button" className={styles.cancelButton} disabled={confirming} onClick={() => onOpenChange(false)}>
            {cancelLabel}
          </button>
          <button type="button" className={styles.dangerButton} disabled={confirming} onClick={onConfirm}>
            {confirmLabel}
          </button>
        </>
      )}
    >
      <DialogNote tone="warning">{children}</DialogNote>
    </WorkspaceDialog>
  );
}

export function DialogStack({ children }: { children: ReactNode }) {
  return <div className={styles.stack}>{children}</div>;
}

export function DialogGroup({ title, children }: { title: string; children: ReactNode }) {
  return <section className={styles.group}><h3 className={styles.groupTitle}>{title}</h3>{children}</section>;
}

export function DialogStats({ children }: { children: ReactNode }) {
  return <div className={styles.stats}>{children}</div>;
}

export function DialogStat({ label, value }: { label: string; value: ReactNode }) {
  return <div className={styles.stat}><span className={styles.label}>{label}</span><span className={styles.value}>{value}</span></div>;
}

export function DialogNote({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "warning" }) {
  return <div className={`${styles.note} ${tone === "warning" ? styles.warning : ""}`}>{children}</div>;
}

export function DialogLinks({ children }: { children: ReactNode }) {
  return <div className={styles.links}>{children}</div>;
}

export function DialogLink({ href, children }: { href: string; children: ReactNode }) {
  return <Link href={href} className={styles.link}><span>{children}</span><span aria-hidden="true">→</span></Link>;
}
