import { useWorkspaceTab, useWorkspaceDirty } from "@/components/workspace/WorkspaceTabContext";
import surface from "./GuidedStrategyCreate.module.css";
import { Button } from "@/components/workspace/Button";
import { useWorkspaceConfirm } from "@/components/workspace/ConfirmProvider";
import type { CSSProperties } from "react";
import Link from "@/components/workspace/WorkspaceLink";
import { useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";
import { useEffect, useMemo, useState } from "react";

import {
  cloneStrategy,
  createStrategy,
  getStrategyCatalog,
  getStrategyFeatureSupport,
  validateStrategy,
} from "@/api/strategies";
import { SelectControl } from "@/components/workspace/SelectControl";
import { useI18n } from "@/i18n/provider";
import { portfolioMessages } from "@/i18n/messages/portfolio";
import type {
  StrategyCatalogItem,
  StrategyCreate,
  StrategyFeatureSupport,
  StrategyOut,
  StrategyType,
  StrategyValidation,
} from "@/types/strategy";
import { getStrategyCategoryPresentation } from "@/utils/strategy";
import {
  cloneRecord,
  getPathValue,
  openSignalRange,
  parseGuidedNumberInput,
  setPathValue,
  STRATEGY_GUIDANCE,
  type GuidedFieldDefinition,
} from "@/utils/strategyCreateGuidance";
import { buildStrategyCloneDraft } from "@/utils/strategyClone";

type CreationView = "hub" | "manual";
type FieldErrors = Record<string, string>;

const STEP_COUNT = 5;

function interpolate(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (current, [key, value]) => current.replaceAll(`{${key}}`, String(value)),
    template,
  );
}


function formatValue(value: unknown, field?: GuidedFieldDefinition): string {
  if (field?.kind === "percent" && typeof value === "number") return `${Number((value * 100).toFixed(4))}%`;
  if (typeof value === "boolean") return value ? "On" : "Off";
  if (value === null || value === undefined || value === "") return "—";
  return String(value);
}

interface GuidedStrategyCreateProps {
  projectId?: string;
  cloneSource?: StrategyOut | null;
}

export default function GuidedStrategyCreate({ cloneSource = null, projectId }: GuidedStrategyCreateProps) {
  const confirm = useWorkspaceConfirm();
  const router = useRouter();
  const workspaceTab = useWorkspaceTab();
  const fieldId = (path: string) => `${workspaceTab ? `${workspaceTab.id}-` : ""}strategy-create-${path.replaceAll(".", "-")}`;
  const { locale, messages } = useI18n();
  const copy = messages.strategyCreate;
  const isZh = locale === "zh-CN";
  const fieldCopy = copy.fields as Record<string, { label: string; hint: string }>;
  const typeCopy = copy.types as Record<StrategyType, { title: string; summary: string; suitable: string; data: string }>;

  const [view, setView] = useState<CreationView>("hub");
  const [step, setStep] = useState(0);
  const [catalog, setCatalog] = useState<StrategyCatalogItem[]>([]);
  const [featureSupport, setFeatureSupport] = useState<StrategyFeatureSupport | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [selectedType, setSelectedType] = useState<StrategyType | null>(null);
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [initialParams, setInitialParams] = useState<Record<string, unknown>>({});
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [dirty, setDirty] = useState(false);
  useWorkspaceDirty("strategy-wizard", dirty);
  const [showAdvancedSignal, setShowAdvancedSignal] = useState(false);
  const [showAdvancedRisk, setShowAdvancedRisk] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [validation, setValidation] = useState<StrategyValidation | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [validating, setValidating] = useState(false);
  const [saving, setSaving] = useState(false);
  const isCloneMode = cloneSource != null;

  const loadCatalog = async () => {
    setCatalogLoading(true);
    setCatalogError(null);
    try {
      const [catalogItems, support] = await Promise.all([
        getStrategyCatalog(),
        getStrategyFeatureSupport(),
      ]);
      if (cloneSource && !catalogItems.some((item) => item.strategy_type === cloneSource.strategy_type)) {
        throw new Error(copy.clone.unsupportedType.replace("{type}", cloneSource.strategy_type));
      }
      setCatalog(catalogItems);
      setFeatureSupport(support);
    } catch (error) {
      setCatalogError(error instanceof Error ? error.message : copy.catalog.failed);
    } finally {
      setCatalogLoading(false);
    }
  };

  useEffect(() => {
    void loadCatalog();
    // The loader is intentionally stable for this one-time request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!cloneSource) return;
    const draft = buildStrategyCloneDraft(cloneSource);
    setView("manual");
    setStep(1);
    setSelectedType(draft.strategyType);
    setParams(cloneRecord(draft.params));
    setInitialParams(cloneRecord(draft.params));
    setName(draft.name);
    setDescription(draft.description);
    setErrors({});
    setValidation(null);
    setValidationError(null);
    setDirty(false);
  }, [cloneSource]);

  const selectedCatalog = useMemo(
    () => catalog.find((item) => item.strategy_type === selectedType) ?? null,
    [catalog, selectedType],
  );

  const invalidate = () => {
    setDirty(true);
    setValidation(null);
    setValidationError(null);
  };

  const chooseType = async (strategyType: StrategyType) => {
    if (strategyType === selectedType) return;
    if (selectedType && dirty && typeof window !== "undefined" && !(await confirm(copy.wizard.changeWarning))) return;
    const template = catalog.find((item) => item.strategy_type === strategyType);
    if (!template) return;
    const defaults = cloneRecord(template.defaults);
    setSelectedType(strategyType);
    setParams(defaults);
    setInitialParams(cloneRecord(defaults));
    setErrors({});
    setValidation(null);
    setValidationError(null);
    setDirty(false);
    setShowAdvancedSignal(false);
    setShowAdvancedRisk(false);
  };

  const updateField = (field: GuidedFieldDefinition, value: unknown) => {
    setParams((current) => {
      let next = setPathValue(current, field.path, value);
      if (field.path === "signal.fast_indicator.kind" || field.path === "signal.slow_indicator.kind") {
        const prefix = field.path.includes("fast_indicator") ? "fast_indicator" : "slow_indicator";
        const available = value === "ema"
          ? featureSupport?.trend.ema_windows ?? []
          : featureSupport?.trend.sma_windows ?? [];
        const windowPath = `signal.${prefix}.window`;
        if (available.length > 0 && !available.includes(Number(getPathValue(next, windowPath)))) {
          next = setPathValue(next, windowPath, available[0]);
        }
      }
      return next;
    });
    setErrors((current) => {
      const next = { ...current };
      delete next[field.path];
      return next;
    });
    invalidate();
  };

  const buildParams = (): Record<string, unknown> => {
    let result = cloneRecord(params);
    result = setPathValue(result, "universe.symbols", []);
    result = setPathValue(result, "universe.selection_mode", "all_common_stock");
    result = setPathValue(result, "metadata.description", description.trim());
    result = setPathValue(result, "metadata.schema_version", Number(getPathValue(result, "metadata.schema_version")) || 1);
    return result;
  };

  const buildPayload = (): StrategyCreate => {
    if (!selectedType) throw new Error(copy.errors.validateFailed);
    return {
      ...(projectId ? {project_id:projectId} : {}),
      name: name.trim(),
      description: description.trim(),
      strategy_type: selectedType,
      status: "draft",
      params: buildParams(),
    };
  };

  const validateFields = (fields: GuidedFieldDefinition[]): FieldErrors => {
    const next: FieldErrors = {};
    fields.forEach((field) => {
      if (field.kind === "boolean" || field.kind === "select" || field.kind === "text") return;
      const rawValue = getPathValue(params, field.path);
      const value = Number(rawValue);
      const range = openSignalRange(field, selectedCatalog?.parameter_schema);
      if (rawValue === "" || !Number.isFinite(value)) {
        next[field.path] = copy.errors.invalidNumber;
      } else if (field.integer && !Number.isInteger(value)) {
        next[field.path] = copy.errors.integerRequired;
      } else if (range) {
        if (!range.contains(value)) next[field.path] = interpolate(copy.parameters.allowedRange, { range: range.label });
      } else if (field.min !== undefined && value < field.min) {
        next[field.path] = interpolate(copy.errors.belowMinimum, { value: field.kind === "percent" ? `${field.min * 100}%` : field.min });
      } else if (field.max !== undefined && value > field.max) {
        next[field.path] = interpolate(copy.errors.aboveMaximum, { value: field.kind === "percent" ? `${field.max * 100}%` : field.max });
      }
    });
    return next;
  };

  const validateCurrentStep = (): boolean => {
    let next: FieldErrors = {};
    if (step === 0 && !selectedType) next.strategyType = copy.errors.typeRequired;
    if (step === 1) {
      if (!name.trim()) next.name = copy.errors.nameRequired;
      if (description.length > 500) next.description = copy.errors.descriptionTooLong;
    }
    if (step === 2) {
      if (selectedType) {
        next = validateFields(STRATEGY_GUIDANCE[selectedType].signal);
        if (selectedType === "island_reversal" && Number(getPathValue(params, "signal.max_island_bars")) < Number(getPathValue(params, "signal.min_island_bars"))) {
          next["signal.max_island_bars"] = copy.errors.islandRange;
        }
        if (selectedType === "double_bottom" && Number(getPathValue(params, "signal.max_bottom_spacing")) < Number(getPathValue(params, "signal.min_bottom_spacing"))) {
          next["signal.max_bottom_spacing"] = copy.errors.bottomSpacing;
        }
        if (selectedType === "head_shoulders_bottom" && Number(getPathValue(params, "signal.max_segment_bars")) < Number(getPathValue(params, "signal.min_segment_bars"))) next["signal.max_segment_bars"] = copy.errors.segmentRange;
        if (selectedType === "rounded_bottom" && Number(getPathValue(params, "signal.max_lookback")) < Number(getPathValue(params, "signal.min_lookback"))) next["signal.max_lookback"] = copy.errors.lookbackRange;
        if (selectedType === "v_reversal" && Number(getPathValue(params, "signal.consolidation_max_bars")) < Number(getPathValue(params, "signal.consolidation_min_bars"))) next["signal.consolidation_max_bars"] = copy.errors.consolidationRange;
        if (["double_bottom", "head_shoulders_bottom"].includes(selectedType) && Number(getPathValue(params, "signal.rebound_volume_ratio_min")) > Number(getPathValue(params, "signal.rebound_volume_ratio_max"))) next["signal.rebound_volume_ratio_max"] = copy.errors.reboundVolumeRange;
        if (selectedType === "rounded_bottom" && Number(getPathValue(params, "signal.vertex_position_min")) > Number(getPathValue(params, "signal.vertex_position_max"))) next["signal.vertex_position_max"] = copy.errors.vertexRange;
        if (selectedType === "support_resistance") {
          if (!getPathValue(params, "signal.support_bounce_enabled")) next["signal.support_bounce_enabled"] = copy.errors.supportMode;
          const covered = Number(getPathValue(params, "signal.pivot_left_bars")) + Number(getPathValue(params, "signal.pivot_right_bars")) + 1;
          if (Number(getPathValue(params, "signal.detection_window")) < covered) next["signal.detection_window"] = copy.errors.detectionWindow;
        }
      }
    }
    if (step === 3 && selectedType) {
      next = validateFields(STRATEGY_GUIDANCE[selectedType].risk);
      if (["island_reversal", "double_bottom", "head_shoulders_bottom", "rounded_bottom", "v_reversal"].includes(selectedType)) {
        const stage1 = Number(getPathValue(params, "risk.stage_1_target_pct"));
        const stage2 = Number(getPathValue(params, "risk.stage_2_target_pct"));
        const stage3 = Number(getPathValue(params, "risk.stage_3_target_pct"));
        if (!(stage1 < stage2 && stage2 < stage3 && stage3 === 1)) next["risk.stage_3_target_pct"] = copy.errors.stageTargets;
      }
    }
    setErrors(next);
    const first = Object.keys(next)[0];
    if (first && typeof document !== "undefined") {
      window.setTimeout(() => document.getElementById(fieldId(first))?.focus(), 0);
    }
    return Object.keys(next).length === 0;
  };

  const nextStep = () => {
    if (!validateCurrentStep()) return;
    setStep((current) => Math.min(STEP_COUNT - 1, current + 1));
  };

  const runValidation = async () => {
    setValidation(null);
    setValidationError(null);
    setValidating(true);
    try {
      const payload = buildPayload();
      const data = await validateStrategy(payload);
      setValidation(data);
    } catch (error) {
      setValidationError(error instanceof Error ? error.message : copy.errors.validateFailed);
    } finally {
      setValidating(false);
    }
  };

  const save = async () => {
    if (!validation || saving) return;
    setSaving(true);
    setValidationError(null);
    try {
      const payload = buildPayload();
      const idempotencyKey = (globalThis.crypto as Crypto | undefined)?.randomUUID?.() ?? String(Date.now());
      const created = cloneSource
        ? await cloneStrategy(
            cloneSource.id,
            {
              name: payload.name,
              description: payload.description,
              params: payload.params,
            },
            idempotencyKey,
          )
        : await createStrategy(payload, idempotencyKey);
      setDirty(false);
      const href = `/strategies/${encodeURIComponent(created.id)}?created=1${cloneSource ? "&cloned=1" : ""}`;
      await (workspaceTab ? workspaceTab.replacePage(href) : router.push(href));
    } catch (error) {
      setValidationError(error instanceof Error ? error.message : copy.errors.createFailed);
      setSaving(false);
    }
  };

  const stepLabels = [
    copy.wizard.stepType,
    copy.wizard.stepBasics,
    copy.wizard.stepSignal,
    copy.wizard.stepRisk,
    copy.wizard.stepReview,
  ];

  const renderHub = () => (
    <div className={surface.surface1}>
      <section className={surface.panel}>
        <h2 className={surface.sectionTitle}>{copy.hub.title}</h2>
        <p className={surface.sectionSubtitleStatic}>{copy.hub.subtitle}</p>
        <div className={surface.pathGrid}>
          <article className={surface.surface2}>
            <div className={surface.pathIconStatic}>01</div>
            <h3 className={surface.cardTitle}>{copy.hub.manualTitle}</h3>
            <p className={surface.cardTextStatic}>{copy.hub.manualDescription}</p>
            <Button variant="primary" type="button" onClick={() => setView("manual")} className={surface.primaryButtonStatic}>
              {copy.hub.manualAction}
            </Button>
          </article>
          <article className={surface.pathCard}>
            <div className={surface.pathIconStatic}>02</div>
            <h3 className={surface.cardTitle}>{copy.hub.agentTitle}</h3>
            <p className={surface.cardTextStatic}>{copy.hub.agentDescription}</p>
            <div className={surface.surface3}>
              <ResearchLink
                href={projectId?`/research/new?project_id=${encodeURIComponent(projectId)}`:"/research"}
                title={copy.hub.categoryTitle}
                description={copy.hub.categoryDescription}
                action={copy.hub.categoryAction}
              />
            </div>
          </article>
        </div>
      </section>
      <div className={surface.safetyStatic}>{copy.hub.safety}</div>
    </div>
  );

  const renderTypeStep = () => {
    if (catalogLoading) return <section className={surface.panel}><p>{copy.catalog.loading}</p></section>;
    if (catalogError) return (
      <section className={surface.panel}>
        <p className={surface.surface4}>{copy.catalog.failed}</p>
        <p className={surface.mutedStatic}>{catalogError}</p>
        <Button variant="secondary" type="button" onClick={() => void loadCatalog()} className={surface.secondaryButtonStatic}>{copy.catalog.retry}</Button>
      </section>
    );
    return (
      <section className={surface.panel}>
        <h2 className={surface.sectionTitle}>{copy.wizard.stepType}</h2>
        <p className={surface.sectionSubtitleStatic}>{copy.catalog.execution}</p>
        <div className={surface.templateGrid}>
          {catalog.map(({ strategy_type: strategyType }) => {
            const guidance = typeCopy[strategyType];
            const selected = selectedType === strategyType;
            const presentation = getStrategyCategoryPresentation(strategyType, locale);
            return (
              <Button variant="secondary"
                key={strategyType}
                type="button"
                aria-pressed={selected}
                onClick={() => chooseType(strategyType)}
                className={surface.templateCardBase} style={templateCardStyle(presentation.accent, presentation.accentRgb, selected)}
              >
                <div className={surface.cardHeader}>
                  <strong className={surface.inline1} style={{ color: presentation.accent }}>{guidance.title}</strong>
                </div>
                <code className={surface.codeBase} style={codeStyle(presentation.accent)}>{strategyType}</code>
                <p className={surface.cardTextStatic}>{guidance.summary}</p>
                <p className={surface.miniTextStatic}><strong>{isZh ? "适用：" : "Suitable: "}</strong>{guidance.suitable}</p>
                <p className={surface.miniTextStatic}><strong>{isZh ? "数据：" : "Data: "}</strong>{guidance.data}</p>
                {selected ? <span className={surface.selectedPillBase} style={selectedPillStyle(presentation.accent, presentation.accentRgb)}>{copy.wizard.selected}</span> : null}
              </Button>
            );
          })}
        </div>
        {errors.strategyType ? <p role="alert" className={surface.errorStatic}>{errors.strategyType}</p> : null}
      </section>
    );
  };

  const renderBasicsStep = () => (
    <section className={surface.panel}>
      <h2 className={surface.sectionTitle}>{copy.basics.title}</h2>
      <p className={surface.sectionSubtitleStatic}>{copy.basics.subtitle}</p>
      <div className={surface.formGrid}>
        <FieldShell label={copy.basics.name} error={errors.name} inputId={fieldId("name")} full>
          <input
            id={fieldId("name")}
            value={name}
            maxLength={128}
            onChange={(event) => { setName(event.target.value); invalidate(); setErrors((current) => ({ ...current, name: "" })); }}
            placeholder={copy.basics.namePlaceholder}
            className={surface.inputBase} style={inputStyle(Boolean(errors.name))}
          />
        </FieldShell>
        <FieldShell label={copy.basics.description} error={errors.description} inputId={fieldId("description")} full>
          <textarea
            id={fieldId("description")}
            value={description}
            maxLength={500}
            rows={4}
            onChange={(event) => { setDescription(event.target.value); invalidate(); setErrors((current) => ({ ...current, description: "" })); }}
            placeholder={copy.basics.descriptionPlaceholder}
            className={surface.inputBase} style={{ ...inputStyle(Boolean(errors.description)), resize: "vertical" }}
          />
          <span className={surface.counter}>{description.length}/500</span>
        </FieldShell>
      </div>
    </section>
  );

  const renderFields = (fields: GuidedFieldDefinition[], showAdvanced: boolean) => {
    const visible = fields.filter((field) => !field.advanced || showAdvanced);
    return <div className={surface.fieldGrid}>{visible.map((field) => renderField(field))}</div>;
  };

  const renderField = (field: GuidedFieldDefinition) => {
    const copyForField = fieldCopy[field.key];
    const value = getPathValue(params, field.path);
    const defaultValue = getPathValue(initialParams, field.path);
    const error = errors[field.path];
    const options = getOptions(field);
    const limits = openSignalRange(field, selectedCatalog?.parameter_schema);
    const { min, max } = limits ?? field;
    const range = limits?.label ?? [min !== undefined ? formatValue(min, field) : "−∞", max !== undefined ? formatValue(max, field) : "+∞"].join(" – ");
    const referenceValue = isCloneMode ? copy.clone.sourceValue : copy.parameters.defaultValue;
    const hints = [copyForField?.hint, interpolate(referenceValue, { value: formatValue(defaultValue, field) })];
    if (field.kind === "number" || field.kind === "percent") hints.push(interpolate(copy.parameters.allowedRange, { range }));

    return (
      <FieldShell key={field.path} label={copyForField?.label ?? field.path} hint={hints.filter(Boolean).join(" · ")} error={error} inputId={fieldId(field.path)}>
        {field.kind === "boolean" ? (
          <label className={surface.switchStatic}>
            <input
              id={fieldId(field.path)}
              type="checkbox"
              checked={Boolean(value)}
              onChange={(event) => updateField(field, event.target.checked)}
            />
            <span>{Boolean(value) ? (isZh ? "已启用" : "Enabled") : (isZh ? "未启用" : "Disabled")}</span>
          </label>
        ) : field.kind === "select" ? (
          <SelectControl
            id={fieldId(field.path)}
            value={String(value ?? "")}
            onValueChange={(nextValue) => {
              const option = options.find((candidate) => String(candidate.value) === nextValue);
              updateField(field, option?.value ?? nextValue);
            }}
            invalid={Boolean(error)}
            options={options.map((option) => ({ value: String(option.value), label: option.label }))}
          />
        ) : field.kind === "text" ? (
          <input id={fieldId(field.path)} value={String(value ?? "")} className={surface.inputBase} style={inputStyle(Boolean(error))}
            onChange={(event) => updateField(field, event.target.value)} />
        ) : (
          <div className={surface.surface5}>
            <input
              id={fieldId(field.path)}
              type="number"
              value={value === "" ? "" : field.kind === "percent" ? Number(value ?? 0) * 100 : Number(value ?? 0)}
              min={min === undefined ? undefined : field.kind === "percent" ? min * 100 : min}
              max={max === undefined ? undefined : field.kind === "percent" ? max * 100 : max}
              step={field.step ?? "any"}
              onChange={(event) => {
                const rawValue = event.target.value;
                updateField(field, parseGuidedNumberInput(rawValue, field.kind === "percent"));
              }}
              className={surface.inputBase} style={{ ...inputStyle(Boolean(error)), paddingRight: field.kind === "percent" ? 38 : 12 }}
            />
            {field.kind === "percent" ? <span className={surface.unit}>{copy.parameters.percentageUnit}</span> : null}
          </div>
        )}
      </FieldShell>
    );
  };

  const getOptions = (field: GuidedFieldDefinition): Array<{ label: string; value: string | number }> => {
    if (!field.dynamicOptions) return field.options ?? [];
    const indicator = field.dynamicOptions === "fast_window" ? "fast_indicator" : "slow_indicator";
    const kind = String(getPathValue(params, `signal.${indicator}.kind`) ?? "ema");
    const windows = kind === "ema" ? featureSupport?.trend.ema_windows ?? [] : featureSupport?.trend.sma_windows ?? [];
    return windows.map((window) => ({ label: String(window), value: window }));
  };

  const renderSignalStep = () => {
    if (!selectedType) return null;
    const fields = STRATEGY_GUIDANCE[selectedType].signal;
    const hasAdvanced = fields.some((field) => field.advanced);
    return (
      <section className={surface.panel}>
        <h2 className={surface.sectionTitle}>{copy.parameters.signalTitle}</h2>
        <p className={surface.sectionSubtitleStatic}>{copy.parameters.signalSubtitle}</p>
        {selectedType === "support_resistance" ? (
          <div className={surface.surface6}>
            <div>
              <strong>{isZh ? "固定四状态规则" : "Fixed Four-Regime Policy"}</strong>
              <p className={surface.static1}>
                {isZh
                  ? "上行和震荡时只允许支撑反弹入场。支撑线必须持平或向上，且支撑和压力通道有效。下行和过渡时保留候选记录，暂停买入。确认下行后，已有持仓在下一有效开盘退出。"
                  : "Only support bounces can enter during uptrends and ranges. Support must be flat or rising and the channel must be valid. Downtrends and transitions retain candidate records but block entries. A confirmed downtrend triggers an exit at the next valid open."}
              </p>
            </div>
            <p className={surface.static2}>
              {isZh
                ? "同日可准入候选由 signal strength 排序；Beta posterior 仅作为形态统计证据。"
                : "Signal strength ranks eligible same-day candidates; the Beta posterior is setup evidence only."}
            </p>
          </div>
        ) : null}
        <h3 className={surface.groupTitle}>{copy.parameters.core}</h3>
        {renderFields(fields.filter((field) => !field.advanced), true)}
        {hasAdvanced ? (
          <details open={showAdvancedSignal} onToggle={(event) => setShowAdvancedSignal((event.currentTarget as HTMLDetailsElement).open)} className={surface.details}>
            <summary className={surface.summaryStatic}>{showAdvancedSignal ? copy.parameters.hideAdvanced : copy.parameters.showAdvanced}</summary>
            <div className={surface.surface7}>{renderFields(fields.filter((field) => field.advanced), true)}</div>
          </details>
        ) : null}
      </section>
    );
  };

  const renderRiskStep = () => {
    if (!selectedType) return null;
    const fields = STRATEGY_GUIDANCE[selectedType].risk;
    const hasAdvanced = fields.some((field) => field.advanced);
    return (
      <section className={surface.panel}>
        <h2 className={surface.sectionTitle}>{copy.parameters.riskTitle}</h2>
        <p className={surface.sectionSubtitleStatic}>{copy.parameters.riskSubtitle}</p>
        <h3 className={surface.groupTitle}>{copy.parameters.core}</h3>
        {renderFields(fields.filter((field) => !field.advanced), true)}
        {hasAdvanced ? (
          <details open={showAdvancedRisk} onToggle={(event) => setShowAdvancedRisk((event.currentTarget as HTMLDetailsElement).open)} className={surface.details}>
            <summary className={surface.summaryStatic}>{showAdvancedRisk ? copy.parameters.hideAdvanced : copy.parameters.showAdvanced}</summary>
            <div className={surface.surface7}>{renderFields(fields.filter((field) => field.advanced), true)}</div>
          </details>
        ) : null}
        <ExecutionSummary copy={copy.parameters} params={params} />
      </section>
    );
  };

  const renderReviewStep = () => {
    const payload = (() => { try { return buildPayload(); } catch { return null; } })();
    return (
      <section className={surface.panel}>
        <h2 className={surface.sectionTitle}>{copy.review.title}</h2>
        <p className={surface.sectionSubtitleStatic}>{copy.review.subtitle}</p>
        <div className={surface.reviewGrid}>
          <ReviewItem label={copy.review.type} value={selectedType ? `${typeCopy[selectedType].title} · ${selectedType}` : "—"} />
          <ReviewItem label={copy.review.name} value={name || "—"} />
          <ReviewItem label={copy.review.execution} value={copy.review.executionValue} wide />
        </div>
        <div className={surface.inline2} style={{ borderColor: validation ? "var(--line)" : validationError ? "var(--line)" : "var(--line)" }}>
          <strong>{validation ? copy.review.validationPassed : validationError ? copy.review.validationFailed : copy.review.validationPending}</strong>
          {validationError ? <p className={surface.surface8}>{validationError}</p> : null}
        </div>
        <div className={surface.reviewActions}>
          <Button variant="secondary" type="button" disabled={validating || saving} onClick={() => void runValidation()} className={surface.secondaryButtonStatic}>
            {validating ? copy.wizard.validating : copy.wizard.validate}
          </Button>
          <Button variant="primary" type="button" disabled={!validation || saving || validating} onClick={() => void save()} className={surface.primaryButtonStatic}>
            {saving ? copy.wizard.saving : copy.wizard.save}
          </Button>
        </div>
        {payload ? <details className={surface.details}><summary className={surface.summaryStatic}>{copy.review.payload}</summary><pre className={surface.json}>{JSON.stringify(payload, null, 2)}</pre></details> : null}
        {validation ? <details className={surface.details}><summary className={surface.summaryStatic}>{copy.review.normalized}</summary><pre className={surface.json}>{JSON.stringify(validation.normalized_params, null, 2)}</pre></details> : null}
      </section>
    );
  };

  const renderManual = () => (
    <div>
      <div className={surface.wizardTop}>
        <Button variant="ghost"
          type="button"
          onClick={() => {
            if (cloneSource) {
              void router.push(`/strategies/${encodeURIComponent(cloneSource.id)}`);
              return;
            }
            setView("hub");
            setStep(0);
          }}
          className={surface.textButtonStatic}
        >
          {isCloneMode ? copy.clone.cancel : copy.wizard.exit}
        </Button>
        <span className={surface.mutedStatic}>{selectedCatalog ? `${typeCopy[selectedCatalog.strategy_type].title} · ${selectedCatalog.strategy_type}` : copy.wizard.stepType}</span>
      </div>
      {cloneSource ? (
        <div className={surface.cloneSourceStatic}>
          <strong>{copy.clone.title}</strong>
          <span>{interpolate(copy.clone.sourceSummary, { name: cloneSource.name, version: cloneSource.version, type: cloneSource.strategy_type })}</span>
          <small>{copy.clone.independentDraft}</small>
        </div>
      ) : null}
      <ol aria-label={isZh ? "创建策略步骤" : "Strategy creation steps"} className={surface.stepper}>
        {stepLabels.map((label, index) => (
          <li key={label} aria-current={index === step ? "step" : undefined} className={surface.stepBase} style={stepStyle(index, step)}>
            <span className={surface.stepNumberBase} style={stepNumberStyle(index, step)}>{index + 1}</span><span>{label}</span>
          </li>
        ))}
      </ol>
      {step === 3 && !!selectedCatalog?.research_presets?.length && <details>
        <summary>{portfolioMessages[locale].researchPresets}</summary>
        {selectedCatalog.research_presets.map(preset=><Button key={preset.key} type="button" onClick={()=>{
          let next=params;
          for(const [path,factor] of Object.entries(preset.scale)){
            const base=getPathValue(initialParams,path);
            if(typeof base==="number")next=setPathValue(next,path,Number((base*factor).toFixed(6)));
          }
          for(const [path,value] of Object.entries(preset.values))next=setPathValue(next,path,value);
          setParams(next);
          invalidate();
        }}>{preset.grade} · {isZh?preset.label_zh:preset.label_en}</Button>)}
      </details>}
      {step === 0 ? renderTypeStep() : step === 1 ? renderBasicsStep() : step === 2 ? renderSignalStep() : step === 3 ? renderRiskStep() : renderReviewStep()}
      <div className={surface.footer}>
        <Button variant="secondary" type="button" disabled={step === 0 || (isCloneMode && step === 1) || saving || validating} onClick={() => { setErrors({}); setStep((current) => Math.max(0, current - 1)); }} className={surface.secondaryButtonStatic}>{copy.wizard.back}</Button>
        {step < STEP_COUNT - 1 ? <Button variant="primary" type="button" disabled={catalogLoading || Boolean(catalogError)} onClick={nextStep} className={surface.primaryButtonStatic}>{copy.wizard.next}</Button> : null}
      </div>
    </div>
  );

  if (isCloneMode && catalogError) {
    return (
      <section className={surface.panel}>
        <h2 className={surface.sectionTitle}>{copy.clone.loadFailed}</h2>
        <p className={surface.surface4}>{catalogError}</p>
        <div className={surface.surface9}>
          <Button variant="secondary" type="button" onClick={() => void loadCatalog()} className={surface.secondaryButtonStatic}>{copy.catalog.retry}</Button>
          {cloneSource ? <Link href={`/strategies/${encodeURIComponent(cloneSource.id)}`} className={surface.static3}>{copy.clone.cancel}</Link> : null}
        </div>
      </section>
    );
  }

  return <>{projectId&&<p>{isZh?'新策略将以研究成果用途关联当前项目。':'The new strategy will be linked to this project as a research outcome.'} <Link href={`/research/projects/${projectId}?project_tab=strategies`}>{isZh?'返回项目策略':'Back to project strategies'}</Link></p>}{view === "hub" ? renderHub() : renderManual()}</>;
}

function ResearchLink({ href, title, description, action }: { href: string; title: string; description: string; action: string }) {
  return (
    <Link href={href} className={surface.agentLinkStatic}>
      <span><strong>{title}</strong><small className={surface.surface10}>{description}</small></span>
      <span className={surface.surface11}>{action} →</span>
    </Link>
  );
}

function FieldShell({ label, hint, error, inputId, full = false, children }: { label: string; hint?: string; error?: string; inputId: string; full?: boolean; children: React.ReactNode }) {
  return (
    <div className={surface.inline3} style={{ gridColumn: full ? "1 / -1" : undefined }}>
      <label htmlFor={inputId} className={surface.labelStatic}>{label}</label>
      {children}
      {error ? <span role="alert" className={surface.errorStatic}>{error}</span> : hint ? <span className={surface.hintStatic}>{hint}</span> : null}
    </div>
  );
}

function ExecutionSummary({ copy, params }: { copy: Record<string, string>; params: Record<string, unknown> }) {
  const rebalance = String(getPathValue(params, "execution.rebalance") ?? "daily");
  return (
    <div className={surface.surface7}>
      <h3 className={surface.groupTitle}>{copy.executionTitle}</h3>
      <div className={surface.executionGrid}>
        <ReviewItem label={copy.timeframe} value={copy.timeframeValue} />
        <ReviewItem label={copy.signalTiming} value={copy.signalTimingValue} />
        <ReviewItem label={copy.fillTiming} value={copy.fillTimingValue} />
        <ReviewItem label={copy.rebalance} value={interpolate(copy.rebalanceValue, { value: rebalance })} />
      </div>
    </div>
  );
}

function ReviewItem({ label, value, wide = false }: { label: string; value: string; wide?: boolean }) {
  return <div className={surface.inline4} style={{ gridColumn: wide ? "1 / -1" : undefined }}><span className={surface.hintStatic}>{label}</span><strong>{value}</strong></div>;
}

const stepStyle = (index: number, current: number): CSSProperties => ({ border: `1px solid ${index === current ? "var(--accent)" : "var(--line)"}`, color: index <= current ? "var(--ink)" : "var(--muted)", background: index === current ? "var(--selected)" : "var(--panel)" });
const stepNumberStyle = (index: number, current: number): CSSProperties => ({ color: index <= current ? "var(--ink)" : "var(--muted)", background: index <= current ? "var(--selected)" : "var(--panel)" });

const templateCardStyle = (_accent: string, _accentRgb: string, selected: boolean): CSSProperties => ({ border: `1px solid ${selected ? "var(--accent)" : "var(--line)"}`, background: selected ? "var(--selected)" : "var(--panel)" });

const codeStyle = (accent: string): CSSProperties => ({ color: accent });
const selectedPillStyle = (accent: string, accentRgb: string): CSSProperties => ({ border: `1px solid rgba(${accentRgb},.52)`, color: accent, background: `rgba(${accentRgb},.2)` });

const inputStyle = (error: boolean): CSSProperties => ({ border: `1px solid ${error ? "var(--danger)" : "var(--control-line)"}` });
