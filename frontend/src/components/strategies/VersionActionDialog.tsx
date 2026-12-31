import { useState } from "react";
import {
  addStrategyRef, admitStrategy, mergeStrategy, previewStrategyMerge,
  replayStrategy, revertStrategy, upgradeStrategy, validateStrategy,
} from "@/api/strategies";
import { Button } from "@/components/workspace/Button";
import { SelectControl } from "@/components/workspace/SelectControl";
import { WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import Link from "@/components/workspace/WorkspaceLink";
import { versionControlMessages } from "@/i18n/messages/version-control";
import { useI18n } from "@/i18n/provider";
import type { StrategyHistory, StrategyHistoryRun, StrategyMergePreview, StrategyMergeSide, StrategyOut, StrategyReplay } from "@/types/strategy";
import { parameterName, parameterValue } from "@/utils/researchWorkspace";
import { prefillUpgrade, strategyVersionChanges } from "@/utils/strategyVersions";
import ui from "@/styles/Research.module.css";
import styles from "./StrategyVersions.module.css";

export type VersionAction =
  | { kind: "branch" | "tag" | "revert" | "admit" | "merge"; item: StrategyOut }
  | { kind: "upgrade"; item: StrategyOut; revision: number }
  | { kind: "verify" | "replay"; item: StrategyOut; run: StrategyHistoryRun };

export default function VersionActionDialog({ action, history, lineage, close, refresh }: {
  action: VersionAction;
  history: StrategyHistory;
  lineage: Set<string>;
  close: () => void;
  refresh: () => void;
}) {
  const { locale } = useI18n();
  const copy = versionControlMessages[locale];
  const { kind, item } = action;
  const main = history.refs.find(ref => ref.kind === "branch" && ref.name === "main")?.strategy_id;
  const branches = history.refs.filter(ref => ref.kind === "branch" && !lineage.has(ref.strategy_id));
  const [branch, setBranch] = useState(branches[0]?.name ?? "");
  const [message, setMessage] = useState("");
  const prefill = action.kind === "upgrade" ? prefillUpgrade(item.strategy_type, action.revision, { ...item.params }) : null;
  const [params, setParams] = useState(() => prefill ? JSON.stringify(prefill.params, null, 2) : "");
  const [validated, setValidated] = useState<StrategyOut["params"] | null>(null);
  const [preview, setPreview] = useState<StrategyMergePreview | null>(null);
  const [choices, setChoices] = useState<Record<string, StrategyMergeSide>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<StrategyOut | null>(null);
  const [report, setReport] = useState<StrategyReplay | null>(null);
  const [done, setDone] = useState(false);
  const ref = kind === "branch" || kind === "tag";
  const run = "run" in action ? action.run : null;
  const version = (id: string) => "v" + history.versions.find(v => v.id === id)?.version;
  const canSave = !!run || ((kind !== "upgrade" || validated) && message.trim() && (kind !== "merge" ||
    (preview && !preview.fast_forward && preview.conflicts.every(c => choices[c.path]))));

  async function perform(ai?: boolean) {
    setBusy(true);
    setError("");
    try {
      if (ai !== undefined && main) {
        const data = await previewStrategyMerge(main, branch, ai);
        if (data.source_id !== branches.find(b => b.name === branch)?.strategy_id ||
            (preview && preview.base_id !== data.base_id)) {
          setPreview(null);
          throw new Error(copy.changed);
        }
        setPreview(data);
        return;
      }
      const text = message.trim();
      switch (action.kind) {
        case "branch":
        case "tag":
          await addStrategyRef(item.id, action.kind, text);
          break;
        case "upgrade": {
          if (validated) {
            setSaved(await upgradeStrategy(item.id, text, { ...validated }));
            break;
          }
          let input: unknown;
          try { input = JSON.parse(params); } catch { throw new Error(copy.invalid); }
          if (!input || typeof input !== "object" || Array.isArray(input)) throw new Error(copy.invalid);
          const result = await validateStrategy({ name: item.name, strategy_type: item.strategy_type, params: { ...input } });
          if (!result.valid) throw new Error(copy.invalid);
          setValidated(result.normalized_params);
          return;
        }
        case "revert":
          if (!main) throw new Error(copy.changed);
          setSaved(await revertStrategy(main, item.id, text));
          break;
        case "merge":
          if (!main || !preview) throw new Error(copy.changed);
          setSaved(await mergeStrategy(main, branch, preview, choices, text));
          break;
        case "admit":
          await admitStrategy(item.id, main ?? null, text);
          break;
        case "verify":
        case "replay":
          setReport(await replayStrategy(item.id, action.run.id, action.kind));
          break;
      }
      setDone(true);
      refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  const tip = { branch: copy.branchTip, tag: copy.tagTip, merge: "", upgrade: copy.upgradeTip,
    revert: copy.revertTip, admit: copy.admitTip, verify: copy.verifyTip, replay: copy.replayTip }[kind];
  const review = kind !== "merge" || (preview && !preview.fast_forward);
  return <WorkspaceDialog open onOpenChange={open => { if (!open && !busy) close(); }}
    title={copy[kind]} description={item.name + " · v" + item.version}
    size={kind === "merge" || kind === "upgrade" ? "wide" : "form"}
    footer={<>
      <Button disabled={busy} onClick={close}>{done ? copy.close : copy.cancel}</Button>
      {!done && review && <Button variant="primary" disabled={busy || !canSave} onClick={() => void perform()}>
        {busy ? copy.busy : copy.confirm + " · " + copy[kind]}
      </Button>}
    </>}>
    <div className={styles.stack}>
      {error && <p role="alert" className={ui.error}>{error}</p>}
      {done ? <>
        {report ? <div className={styles.report}>
          <strong role="status">{report.matched ? copy.matched : copy.different}</strong>
          {report.first_difference && <p>{copy.first} · {report.first_difference}</p>}
          <p>{copy.replay} · {report.replay_id}</p>
          <p>{copy.build} · r{report.algorithm_revision} · {report.binary_sha256}</p>
        </div> : <p role="status">{copy.saved} · {saved
          ? <Link href={"/strategies/" + saved.id}>{saved.name} · v{saved.version}</Link>
          : message}</p>}
      </> : <>
        {tip && <p>{tip}</p>}
        {run && <div className={styles.report}>
          <Link href={"/backtests/" + run.id}>{run.window_start} – {run.window_end} · {run.id}</Link>
          <p>{copy.condition} · {run.conditions || copy.conditionUnknown}</p>
        </div>}
        {kind === "admit" && <>
          <strong>main · {main ? version(main) : copy.pending} → v{item.version}</strong>
          {history.events.filter(event => event.strategy_id === item.id && event.run_id).map(event =>
            <Link key={event.created_at + event.action} href={"/backtests/" + event.run_id}>{copy.run} · {event.run_id}</Link>)}
        </>}
        {action.kind === "upgrade" && <>
          {prefill?.previousAtr !== undefined && <p className={styles.warning} role="status">
            {copy.retiredAtr} · {parameterValue("signal.atr_multiplier", prefill.previousAtr, locale)} → {copy.removed}
          </p>}
          {prefill?.previousSpan !== undefined && <p className={styles.warning} role="status">
            {copy.retiredSpan} · {parameterValue("signal.min_line_span_sessions", prefill.previousSpan, locale)} → {copy.removed}
          </p>}
          <label className={styles.field}>{copy.params}
            <textarea rows={12} spellCheck={false} value={params} disabled={busy}
              onChange={e => { setParams(e.target.value); setValidated(null); setError(""); }} />
          </label>
          {!validated ? <Button disabled={busy} onClick={() => void perform()}>{busy ? copy.busy : copy.preview}</Button> :
            <ul className={styles.references} aria-live="polite">
              {strategyVersionChanges(item, { ...item, params: validated, algorithm_revision: action.revision })
                .map(c => <li key={c.key}>{parameterName(c.key, locale)} · {parameterValue(c.key, c.before, locale)} → {c.after === undefined
                  ? copy.removed : parameterValue(c.key, c.after, locale)}</li>)}
            </ul>}
        </>}
        {kind === "merge" && <>
          <div className={styles.actions}>
            <SelectControl aria-label={copy.selectBranch} value={branch} disabled={busy}
              options={branches.map(b => ({ value: b.name, label: b.name + " · " + version(b.strategy_id) }))}
              onValueChange={name => { setBranch(name); setPreview(null); setChoices({}); setError(""); }} />
            <Button disabled={busy || !branch} onClick={() => void perform(false)}>{busy ? copy.busy : copy.preview}</Button>
            {!!preview?.conflicts.length && <Button disabled={busy} onClick={() => void perform(true)}>{copy.ai}</Button>}
          </div>
          {preview && <>
            <strong>{copy.base} · {version(preview.base_id)}　{branch} · {version(preview.source_id)} → main · v{item.version}</strong>
            <span role="status">{preview.fast_forward ? copy.fastForward : preview.conflicts.length ? copy.conflict : copy.noConflict}</span>
            {preview.ai_error && <p role="alert" className={ui.error}>{preview.ai_error}</p>}
            {preview.conflicts.map(c => {
              const path = c.path.slice(1).split("/").map(s => s.replace(/~1/g, "/").replace(/~0/g, "~")).join(".");
              const value = (side: StrategyMergeSide | "base") =>
                c[side] && typeof c[side] === "object" ? JSON.stringify(c[side]) : parameterValue(path, c[side], locale);
              return <fieldset key={c.path} className={styles.conflict}>
                <legend>{parameterName(path, locale)} · {c.path}</legend>
                <span>{copy.base} · {value("base")}</span>
                {c.suggestion && <strong>{copy.suggestion} · {value(c.suggestion)}</strong>}
                {c.reason && <p>{c.reason}</p>}
                <label className={styles.field}>{copy.resolution}
                  <SelectControl aria-label={copy.resolution + " · " + c.path} disabled={busy} value={choices[c.path] ?? ""}
                    options={[{ value: "", label: copy.choose }, { value: "ours", label: "main · " + value("ours") },
                      { value: "theirs", label: branch + " · " + value("theirs") }]}
                    onValueChange={side => setChoices(old => {
                      const next = { ...old };
                      if (side === "ours" || side === "theirs") next[c.path] = side;
                      else delete next[c.path];
                      return next;
                    })} />
                </label>
              </fieldset>;
            })}
            {!preview.fast_forward && <details><summary>{copy.merged}</summary>
              <pre className={ui.pre}>{JSON.stringify(preview.params, null, 2)}</pre>
            </details>}
          </>}
        </>}
        {!run && review && <label className={styles.field}>
          {kind === "branch" ? copy.branchName : kind === "tag" ? copy.tagName : copy.message}
          <input maxLength={ref ? 64 : 500} required disabled={busy} value={message} onChange={e => setMessage(e.target.value)} />
        </label>}
      </>}
    </div>
  </WorkspaceDialog>;
}
