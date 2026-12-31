import { useEffect, useState } from "react";
import { getStrategyHistory, getStrategyUsage, setCurrentStrategy } from "@/api/strategies";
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
  const [token, setToken] = useState("");
  const [message, setMessage] = useState("");
  const zh = locale === "zh-CN";
  const preview = usage?.strategy_id === target?.id ? usage : null;
  useEffect(() => {
    setUsage(null); setToken(""); setError(""); setMessage("");
    if (!target) return;
    let cancelled = false;
    setLoading(true);
    getStrategyHistory(target.id).then(async history => {
      if (cancelled) return;
      const candidate = history.versions.find(item => item.id === target.id);
      if (!candidate || candidate.execution_unavailable_reason || candidate.status === "archived" ||
          !history.released_ids.includes(target.id) || !history.verified_ids.includes(target.id)) {
        throw new Error(zh ? "此版本尚不能发布，请刷新版本历史。" : "Not eligible for release. Refresh version history.");
      }
      const next = await getStrategyUsage(target.id);
      if (!cancelled) { setToken(history.preview_token); setUsage(next); }
    })
      .catch((cause: unknown) => { if (!cancelled) setError(cause instanceof Error ? cause.message : String(cause)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [target, retry, zh]);
  const confirm = async () => {
    if (!target || !preview || !token || !message.trim() || loading || saving) return;
    setSaving(true); setError("");
    try { onSwitched(await setCurrentStrategy(target.id, token, message.trim())); onClose(); }
    catch (cause) { setUsage(null); setError(cause instanceof Error ? cause.message : String(cause)); }
    finally { setSaving(false); }
  };
  return <WorkspaceDialog open={target !== null} onOpenChange={(open) => { if (!open && !saving) onClose(); }}
    title={copy.switchTitle} description={copy.switchDescription}
    footer={<><Button variant="secondary" disabled={saving} onClick={onClose}>{copy.cancel}</Button>
      <Button disabled={!preview || !token || !message.trim() || loading || saving} onClick={() => void confirm()}>{saving ? copy.switching : copy.switchConfirm}</Button></>}>
    {target && <p><strong>{target.name} · v{target.version}</strong> · {target.status}</p>}
    {target?.execution_unavailable_reason && <p role="status">{target.execution_unavailable_reason === "algorithm_revision_unknown" ? copy.unknownExplanation : copy.unavailableExplanation}</p>}
    {loading && <p role="status">{copy.switchLoading}</p>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
    {!loading && error && <Button variant="secondary" onClick={() => setRetry((value) => value + 1)}>{copy.switchRetry}</Button>}
    {preview && <div className={styles.stack}>
      <label>{zh ? "发布或回退原因" : "Reason for release or rollback"}
        <input value={message} maxLength={500} required disabled={saving} onChange={e => setMessage(e.target.value)} />
      </label>
      <StrategyUsageContent usage={preview} showOrigin={false} />
    </div>}
  </WorkspaceDialog>;
}
