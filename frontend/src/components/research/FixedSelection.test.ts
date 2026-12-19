import { createElement, type ReactNode } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import { I18nProvider } from '@/i18n/provider';
import type { FixedMatrixSelection } from '@/types/research';
import type { ResearchStep } from '@/types/research-topics';
import { SelectionResults } from './WorkspacePanels';

vi.mock('@/components/workspace/WorkspaceLink', () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => createElement('a', { href }, children),
}));

const selection: FixedMatrixSelection = {
  status: 'qualified', policy: {kind: 'oos_cost_robustness', cost_scenarios: ['base', 'stress']},
  policy_hash: 'frozen-policy', experiment_id: 'source-experiment', baseline_candidate_id: 'baseline-candidate',
  baseline_strategy_id: 'baseline-version', baseline_params_hash: 'baseline-params',
  baseline_trial_id: 'baseline-trial', baseline_run_id: 'baseline-run', selected_candidate_id: 'winner',
  selected_params_hash: 'winner-params', selected_at: '2026-11-22T00:00:00Z',
  candidates: [{candidate_id: 'winner', params_hash: 'winner-params', status: 'qualified', stress_excess_return: .02,
    checks: [{metric: 'excess_return', cost_scenario: 'stress', operator: 'gt', value: .02, reference: 0,
      passed: true, reason: null, trial_id: 'stress-trial', run_id: 'exact-stress-run'}]}],
};
const step: ResearchStep = {id: 'step', plan_id: 'plan', sequence: 1, step_type: 'experiment', executor_type: 'quant',
  status: 'completed', experiment_id: 'source-experiment', error_code: null, error_detail: null,
  started_at: null, completed_at: null, selection};
const render = (steps: ResearchStep[]) => renderToStaticMarkup(createElement(I18nProvider, null,
  createElement(SelectionResults, {steps})));

it('shows the frozen winner and links to the exact baseline version and cost run', () => {
  const html = render([step]);
  expect(html).toContain('已冻结候选');
  expect(html).toContain('href="/strategies/baseline-version"');
  expect(html).toContain('href="/backtests/exact-stress-run"');
  expect(html).toContain('stress');
  expect(html).toContain('2%');
});

it('masks unavailable selection evidence without exposing saved values or links', () => {
  const html = render([{...step, selection: null, selection_unavailable_reason: 'sealed_holdout'}]);
  expect(html).toContain('筛选依据暂不可访问');
  expect(html).not.toContain('winner-params');
  expect(html).not.toContain('/backtests/');
});
