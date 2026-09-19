"""Large reports stay bounded; every chapter remains readable without raw JSON."""
import json
from unittest import TestCase
from src.services.research_report_view import report_preview, report_section
from src.schemas.research import ReportSectionOut
from src.research.service import ResearchError


class ReportViewTests(TestCase):
    def test_large_report_is_not_embedded_and_pages_are_bounded(self):
        rows = [{'paramsHash': str(i), 'outOfSampleReturn': .12, 'series': list(range(1000))} for i in range(1000)]
        report = {'status': 'completed', 'sampleGeneralization': rows, 'bestOutOfSampleTrial': {
            'trialId': 'trial', 'metrics': {'total_return': .12, 'series': rows}}}
        preview = report_preview(report)
        self.assertLess(len(json.dumps(preview)), 400)
        self.assertEqual(preview['bestOutOfSampleTrial']['metrics'], {'total_return': .12, 'max_drawdown': None, 'sharpe': None, 'trade_count': None})
        page = ReportSectionOut(**report_section(report, ['sampleGeneralization'], 20, 20)).model_dump()
        self.assertEqual([entry['key'] for entry in page['items']], [str(i) for i in range(20, 40)])
        self.assertEqual((page['total'], page['next_offset']), (1000, 40))
        self.assertEqual(page['items'][0]['fields'][2]['total'], 1000)
        self.assertIsNone(page['items'][0]['fields'][2]['value'])
        self.assertLess(len(json.dumps(page)), 15000)
        self.assertEqual(len(report['sampleGeneralization']), 1000)

    def test_all_fields_and_long_text_remain_accessible(self):
        text = '<script>not executable</script>' + '长' * 5000
        document = {'rows': [{**{f'field{i}': i for i in range(40)}, 'note': text, 'flag': False}]}
        row = report_section(document, ['rows'], 0, 20)['items'][0]
        self.assertEqual(len(row['fields']), 12)
        fields = report_section(document, ['rows', '0'], 40, 20)
        self.assertEqual(fields['items'][0]['value'], text[:300])
        self.assertTrue(fields['items'][0]['truncated'])
        self.assertIs(ReportSectionOut(**fields).items[1].value, False)
        parts, offset = [], 0
        while offset is not None:
            page = report_section(document, ['rows', '0', 'note'], offset, 20)
            parts.append(page['value']); offset = page['next_offset']
        self.assertEqual(''.join(parts), text)
        for path in (['rows', '-1'], ['rows', '999'], ['missing'], ['rows', '0', 'note', 'x']):
            with self.assertRaises(ResearchError): report_section(document, path, 0, 20)
