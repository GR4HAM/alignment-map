"""Offline evidence audit and archived-source integrity regression tests."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.apply_review import checked_draft
from pipeline.backfill import from_record
from pipeline.library import Library, digest, key, parse
from pipeline.maintenance import audited_source_coverage, audit_records
from pipeline.models import dump_markdown_frontmatter, parse_markdown_frontmatter
from pipeline.tests.test_provenance_and_schema import _sample_evidence, _sample_hypothesis, CapturingClient


class AuditCoverageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = Library(self.root / 'library')
        self.addCleanup(self.lib.db.close)
        self.evidence_dir = self.root / 'evidence'
        self.evidence_dir.mkdir()
        self.body = '## Study design\n\nA controlled comparison.\n\n## Observation & Limits\n\nEvidence is limited.\n'
        self.fm = _sample_evidence()
        self.fm.pop('coverage', None)
        path = self.evidence_dir / 'E-010.md'
        path.write_text(dump_markdown_frontmatter(self.fm, self.body))
        self.record = {**self.fm, '_body': self.body, '_path': path}
        source = from_record(self.record)
        raw = (b'<html><body><article class="ltx_document"><h1>Study</h1>'
               b'<h2>Section 4.1</h2><p>' + b'Debate and consultancy were compared. ' * 60 +
               b'</p></article></body></html>')
        self.doc = parse(source, source.source_url, raw, 'html')
        self.lib.save(self.doc, raw)
        self.identity = key(source)
        self.auditor = CapturingClient('fixture-auditor', lambda *_: {
            'agreement': 'agreed', 'auditor_notes': 'Checked.'})

    def audit(self):
        log = []
        audit_records(self.lib, hypotheses={'H-001': _sample_hypothesis()}, questions={}, experiments={},
                      evidence={'E-010': self.record}, ids=['E-010'], missing_only=False,
                      models=(None, None, self.auditor), log=log, evidence_dir=self.evidence_dir)
        return log

    def checked(self):
        with patch.dict('pipeline.apply_review.DIRECTORIES', {'E': self.evidence_dir}):
            return checked_draft(self.lib, 'E-010')

    def test_legacy_audit_stages_verifiable_draft(self):
        self.assertEqual(audited_source_coverage(self.lib, self.record, self.doc)['sha256'], self.doc.sha)
        self.assertTrue(any('Audit passed' in line for line in self.audit()))
        target, _, text = self.checked()
        fm, body = parse_markdown_frontmatter(text)
        self.assertEqual(target, self.record['_path'])
        self.assertEqual(fm['coverage']['sha256'], self.doc.sha)
        self.assertEqual(fm['ai_audit']['agreement'], 'agreed')
        self.assertEqual(body.strip(), self.body.strip())
        self.assertTrue(self.auditor.calls)

    def test_missing_or_changed_checksum_rejected(self):
        self.audit()
        draft = self.lib.path / 'review' / 'E-010.md'
        original = draft.read_text()
        for value in (None, 'f' * 64):
            with self.subTest(checksum=value):
                fm, body = parse_markdown_frontmatter(original)
                if value is None:
                    del fm['coverage']['sha256']
                else:
                    fm['coverage']['sha256'] = value
                text = dump_markdown_frontmatter(fm, body)
                draft.write_text(text)
                stamp = self.lib.get('draft:E-010')
                stamp['draft'] = digest(text)
                self.lib.put('draft:E-010', stamp)
                with self.assertRaises(ValueError):
                    self.checked()
        with self.assertRaisesRegex(ValueError, 'Source version changed'):
            audited_source_coverage(self.lib, {**self.record, 'coverage': {'sha256': 'f' * 64}}, self.doc)

    def test_bad_raw_bytes_and_missing_text_are_held(self):
        self.lib.db.execute('UPDATE documents SET raw=? WHERE source=? AND sha=?',
                            (b'tampered', self.identity, self.doc.sha))
        self.assertTrue(any('checksum' in line for line in self.audit()))
        self.assertFalse((self.lib.path / 'review' / 'E-010.md').exists())
        self.assertFalse(self.auditor.calls)
        self.doc.source.full_text = ''
        with self.assertRaisesRegex(ValueError, 'No archived article text'):
            audited_source_coverage(self.lib, self.record, self.doc)


if __name__ == '__main__':
    unittest.main()
