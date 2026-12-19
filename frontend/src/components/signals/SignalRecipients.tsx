import { useEffect, useState } from "react";
import { listSignalRecipients } from "@/api/signals";
import { Button } from "@/components/workspace/Button";
import { SearchableSelect } from "@/components/workspace/SearchableSelect";
import { useWorkspaceActive } from "@/components/workspace/WorkspaceTabContext";
import { useI18n } from "@/i18n/provider";
import { signalMessages } from "@/i18n/messages/signals";
import { signalRecipients } from "./signalPlanForm";
import styles from "./Signals.module.css";

export function SignalRecipients({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const active = useWorkspaceActive();
  const { locale } = useI18n(); const t = signalMessages[locale];
  const [query, setQuery] = useState(""); const [addresses, setAddresses] = useState<string[]>([]);
  const [error, setError] = useState(""); const [loading, setLoading] = useState(false); const [reload, setReload] = useState(0);
  useEffect(() => {
    if (!active) return;
    let current = true; setLoading(true); setAddresses([]);
    const timer = setTimeout(() => {
      listSignalRecipients(query).then(result => { if (current) { setAddresses(result.items); setError(""); } })
        .catch(reason => { if (current) setError(String(reason)); })
        .finally(() => { if (current) setLoading(false); });
    }, query ? 250 : 0);
    return () => { current = false; clearTimeout(timer); };
  }, [active, query, reload]);
  const selected = signalRecipients(value);
  return <div className={styles.recipients}>
    <label>{t.recipients}<input value={value} placeholder={t.newRecipient} onChange={event => onChange(event.target.value)}/></label>
    <SearchableSelect value="" onValueChange={email => onChange(signalRecipients(`${value},${email}`).join(", "))}
      onSearchChange={setQuery} options={addresses.map(email => ({ value: email, label: email, disabled: selected.includes(email) }))}
      ariaLabel={t.savedRecipients} placeholder={t.savedRecipients} searchPlaceholder={t.searchRecipients} clearSearchLabel={t.clearSearch}
      emptyText={loading ? t.loading : t.noSavedRecipients}/>
    <small className={styles.recipientHint}>{t.recipientHint}</small>
    {error && <p className={styles.error} role="alert">{t.recipientLoadFailed} {error} <Button onClick={() => setReload(value => value + 1)}>{t.retry}</Button></p>}
  </div>;
}
