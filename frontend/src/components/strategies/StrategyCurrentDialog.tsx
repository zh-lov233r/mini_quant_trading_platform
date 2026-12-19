import { useEffect, useState } from "react";
import { getStrategyUsage, setCurrentStrategy } from "@/api/strategies";
import { Button } from "@/components/workspace/Button";
import { WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import { strategyLibraryMessages } from "@/i18n/messages/strategy-library";
import { useI18n } from "@/i18n/provider";
import type { StrategyOut, StrategyUsage } from "@/types/strategy";
import { StrategyUsageContent } from "./StrategyUsagePanel";
import styles from "@/styles/Research.module.css";

export default function StrategyCurrentDialog({ target, onClose, onSwitched }: {
  target: StrategyOut | null;
  onClose: () => void;
  onSwitched: (version: StrategyOut) => void;
}) {
  const { locale } = useI18n();
  const copy = strategyLibraryMessages[locale];
  const [usage, setUsage] = useState<StrategyUsage | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const preview = usage?.strategy_id === target?.id ? usage : null;
  useEffect(() => {
    setUsage(null); setError("");
    if (!target) return;
    let cancelled = false;
    setLoading(true);
    getStrategyUsage(target.id).then((next) => { if (!cancelled) setUsage(next); })
      .catch((cause: unknown) => { if (!cancelled) setError(cause instanceof Error ? cause.message : String(cause)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [target, retry]);
  const confirm = async () => {
    if (!target || !preview || loading || saving) return;
    setSaving(true); setError("");
    try { onSwitched(await setCurrentStrategy(target.id)); onClose(); }
    catch (cause) { setUsage(null); setError(cause instanceof Error ? cause.message : String(cause)); }
    finally { setSaving(false); }
  };
  return <WorkspaceDialog open={target !== null} onOpenChange={(open) => { if (!open && !saving) onClose(); }}
    title={copy.switchTitle} description={copy.switchDescription}
    footer={<><Button variant="secondary" disabled={saving} onClick={onClose}>{copy.cancel}</Button>
      <Button disabled={!preview || loading || saving} onClick={() => void confirm()}>{saving ? copy.switching : copy.switchConfirm}</Button></>}>
    {target && <p><strong>{target.name} · v{target.version}</strong> · {target.status}</p>}
    {target?.execution_unavailable_reason && <p role="status">{target.execution_unavailable_reason === "algorithm_revision_unknown" ? copy.unknownExplanation : copy.unavailableExplanation}</p>}
    {loading && <p role="status">{copy.switchLoading}</p>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
    {!loading && error && <Button variant="secondary" onClick={() => setRetry((value) => value + 1)}>{copy.switchRetry}</Button>}
    {preview && <StrategyUsageContent usage={preview} showOrigin={false} />}
  </WorkspaceDialog>;
}
