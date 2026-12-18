"""Keep the Python and site audit hashes in sync across record kinds."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from pipeline.guardrail import audit_content_hash

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'Node.js is required for cross-language hash tests')
class AuditHashParityTest(unittest.TestCase):
    def js_hash(self, record, body, evidence):
        script = """
import { auditHash } from './src/lib/audit-hash.mjs';
let input = '';
for await (const chunk of process.stdin) input += chunk;
const { record, body, evidence } = JSON.parse(input);
process.stdout.write(auditHash(record, body, new Map(Object.entries(evidence))));
"""
        result = subprocess.run(
            [NODE, '--input-type=module', '-e', script], cwd=ROOT,
            input=json.dumps({'record': record, 'body': body, 'evidence': evidence}),
            text=True, capture_output=True, check=True,
        )
        return result.stdout

    def assert_parity(self, record, body, evidence):
        expected = audit_content_hash(record, body, evidence)
        self.assertEqual(self.js_hash(record, body, evidence), expected)
        return expected

    def test_record_kinds_and_linked_evidence_changes(self):
        link = {'target': 'H-001', 'relation': 'supports', 'applicability': 'partial',
                'finding_id': 'E-001-F1', 'section_anchor': '§ 2',
                'design': {'benchmark': 'Épreuve', 'metrics': ['accuracy', 'cost']},
                'edge_tier': 1, 'human_locked': False}
        evidence = {'E-001': {'publication_status': 'preprint', 'baseline_quality': 'basic',
                              'replication_status': 'single', 'links': [link]}}
        common = {'title': ' Test title ', 'summary': 'Summary',
                  'publication': {'venue': 'Example', 'authors': ['A', 'B']}}
        records = [
            {**common, 'id': 'H-001', 'decision_summary': 'Decision'},
            {**common, 'id': 'Q-001', 'related_hypotheses': ['H-001'],
             'reviewed_sources': [{'evidence_id': 'E-001', 'applicability': 'partial', 'reason': 'Related'}]},
            {**common, 'id': 'X-001', 'targets': {'tests': ['H-001'], 'replicates': ['E-001']},
             'readiness': {'status': 'planned', 'notes': ['first', 'second']}},
            {**common, 'id': 'E-001', 'evidence_type': 'empirical_study',
             'publication_status': 'preprint', 'baseline_quality': 'basic',
             'replication_status': 'single', 'coverage': {'sha256': 'abc'}, 'links': [link]},
        ]
        body = '  Assessment with unicode: café.\n'
        for record in records:
            with self.subTest(kind=record['id']):
                original = self.assert_parity(record, body, evidence)
                changed = copy.deepcopy(evidence)
                changed['E-001']['links'][0]['design']['benchmark'] = 'Changed'
                edited_record = copy.deepcopy(record)
                if record['id'].startswith('E-'):
                    edited_record['links'][0]['design']['benchmark'] = 'Changed'
                self.assertNotEqual(original, self.assert_parity(edited_record, body, changed))
                if not record['id'].startswith('E-'):
                    self.assertNotEqual(original, self.assert_parity(record, body, {}))
                else:
                    deleted = copy.deepcopy(record)
                    deleted['links'] = []
                    self.assertNotEqual(original, self.assert_parity(deleted, body, evidence))


if __name__ == '__main__':
    unittest.main()
