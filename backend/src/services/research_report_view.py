"""Bounded views of saved reports; no report recomputation or evidence copying."""
from itertools import islice
from src.research.service import ResearchError


def report_preview(report):
    if not report:
        return {}
    preview = {key: report[key] for key in ('status', 'decision', 'disclaimer', 'generatedAt') if key in report}
    if report.get('termination'):
        preview['termination'] = {key: report['termination'][key] for key in ('reason', 'earlyStopped') if key in report['termination']}
    if report.get('counts'):
        preview['counts'] = report['counts']
    best = report.get('bestOutOfSampleTrial')
    if best:
        preview['bestOutOfSampleTrial'] = {key: best.get(key) for key in ('trialId', 'backtestRunId', 'costScenario')}
        preview['bestOutOfSampleTrial']['metrics'] = {key: (best.get('metrics') or {}).get(key) for key in ('total_return', 'max_drawdown', 'sharpe', 'trade_count')}
    # An otherwise nonempty report must still be distinguishable from "not ready".
    return preview or {'status': 'available'}


def _cell(key, value):
    kind = 'object' if isinstance(value, dict) else 'array' if isinstance(value, list) else 'value'
    text = value[:300] if isinstance(value, str) else value
    return dict(key=str(key), kind=kind, value=text if kind == 'value' else None,
        total=len(value) if isinstance(value, (dict, list, str)) else 0,
        truncated=isinstance(value, str) and len(value) > 300)


def report_section(document, path, offset, limit):
    node = document
    for key in path:
        if isinstance(node, dict) and key in node:
            node = node[key]
        elif isinstance(node, list) and key.isascii() and key.isdecimal() and int(key) < len(node):
            node = node[int(key)]
        else:
            raise ResearchError('report_section_not_found', 'Report section not found', 404)
    if isinstance(node, str):
        size = limit * 100
        return dict(kind='text', value=node[offset:offset + size], items=[], total=len(node), offset=offset,
            next_offset=offset + size if offset + size < len(node) else None)
    if not isinstance(node, (dict, list)):
        return dict(kind='value', value=node, items=[], total=1, offset=0, next_offset=None)
    pairs = islice(node.items(), offset, offset + limit) if isinstance(node, dict) else enumerate(node[offset:offset + limit], offset)
    items = []
    for key, value in pairs:
        item = _cell(key, value)
        item['fields'] = [_cell(k, v) for k, v in islice(value.items(), 12)] if isinstance(node, list) and isinstance(value, dict) else []
        items.append(item)
    return dict(kind='object' if isinstance(node, dict) else 'array', value=None, items=items,
        total=len(node), offset=offset, next_offset=offset + limit if offset + limit < len(node) else None)
