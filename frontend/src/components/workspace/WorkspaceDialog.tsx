import { createPortal } from "react-dom";
import { useWorkspaceActive } from "@/components/workspace/WorkspaceTabContext";
import {useContext} from 'react';
import {ResearchAppearanceContext,researchAppearance} from '../research/ResearchAppearance';
import { useI18n } from "@/i18n/provider";
import { Button } from "@/components/workspace/Button";
import * as Dialog from "radix-ui/dialog";
import Link from "@/components/workspace/WorkspaceLink";
import { useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";
import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode, RefObject } from "react";

import styles from "./WorkspaceDialog.module.css";

export interface WorkspaceDialogProps {
  initialFocusRef?: RefObject<HTMLElement>;
  triggerLabel?: string;
  title: string;
  layer?: number | string;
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
  layer?: number | string;
  description?: string;
  confirmLabel: string;
  cancelLabel: string;
  confirming?: boolean;
  children: ReactNode;
  onConfirm: () => void;
  onOpenChange: (open: boolean) => void;
}

export function WorkspaceDialog({
  initialFocusRef,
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
  const researchTheme=useContext(ResearchAppearanceContext);
 const workspaceActive=useWorkspaceActive();
  const { locale } = useI18n();
  const router = useRouter();
  const [internalOpen, setInternalOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const open = controlledOpen ?? internalOpen;
  const [bodyContainer, setBodyContainer] = useState<HTMLDivElement | null>(null);
  useEffect(() => { if (open && !bodyContainer) setBodyContainer(document.createElement("div")); }, [open, bodyContainer]);
  const attachBody = useCallback((node: HTMLDivElement | null) => { if (node && bodyContainer) node.appendChild(bodyContainer); }, [bodyContainer]);
  const setOpen = (next: boolean, preserve = false) => {
    if (!next && !preserve) setBodyContainer(null);
    if (controlledOpen == null) setInternalOpen(next);
    onOpenChange?.(next);
  };

  const previousRoute = useRef(router.asPath);
  useEffect(() => {
    if (!workspaceActive) setOpen(false, true);
    else if (previousRoute.current !== router.asPath) setOpen(false);
    previousRoute.current = router.asPath;
    // Closing a hidden tab's dialog must retain its unsaved child form.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [router.asPath, workspaceActive]);

  return (
    <Dialog.Root open={open && workspaceActive && bodyContainer !== null} onOpenChange={next => setOpen(next)}>
      {triggerLabel ? (
        <Dialog.Trigger asChild>
          <Button variant={triggerTone === "primary" ? "primary" : "secondary"} ref={triggerRef} type="button" className={`${styles.trigger} ${triggerTone === "primary" ? styles.triggerPrimary : ""}`}>
            {triggerLabel}
          </Button>
        </Dialog.Trigger>
      ) : null}
      <Dialog.Portal>
        <Dialog.Overlay className={styles.overlay} style={layer === undefined ? undefined : { zIndex: layer }} />
        <Dialog.Content
          style={layer === undefined ? undefined : { zIndex: typeof layer === "number" ? layer + 1 : `calc(${layer} + 1)` }}
          className={`${researchTheme?researchAppearance:''} ${styles.content} ${size === "wide" ? styles.wide : size === "form" ? styles.form : styles.summary}`}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            if (document.activeElement instanceof HTMLElement) returnFocusRef.current = document.activeElement;
            (initialFocusRef?.current || closeRef.current)?.focus();
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            const target = triggerRef.current || returnFocusRef.current;
            if (workspaceActive && target?.isConnected) target.focus();
          }}
        >
          <header className={styles.header}>
            <div>
              <Dialog.Title className={styles.dialogTitle}>{title}</Dialog.Title>
              {description ? <Dialog.Description className={styles.description}>{description}</Dialog.Description> : null}
            </div>
            <Dialog.Close asChild>
              <Button variant="secondary" ref={closeRef} type="button" className={styles.close} aria-label={locale === "zh-CN" ? "关闭" : "Close"}>×</Button>
            </Dialog.Close>
          </header>
          <div className={styles.body} ref={attachBody} />
          {footer ? <footer className={styles.footer}>{footer}</footer> : null}
        </Dialog.Content>
      </Dialog.Portal>
      {bodyContainer && createPortal(children, bodyContainer)}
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
          <Button variant="secondary" type="button" className={styles.cancelButton} disabled={confirming} onClick={() => onOpenChange(false)}>
            {cancelLabel}
          </Button>
          <Button variant="danger" type="button" className={styles.dangerButton} disabled={confirming} onClick={onConfirm}>
            {confirmLabel}
          </Button>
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
