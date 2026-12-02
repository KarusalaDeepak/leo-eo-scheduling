"""Protect the narrow public aggregate-evidence boundary."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from build_scientific_evidence_manifest import PUBLIC_EVIDENCE_FILES, validate_public_path

class ScientificEvidenceManifestTests(unittest.TestCase):
    def test_allowlist_is_unique_and_excludes_raw_or_manuscript_files(self):
        self.assertEqual(len(PUBLIC_EVIDENCE_FILES), len(set(PUBLIC_EVIDENCE_FILES)))
        for path in PUBLIC_EVIDENCE_FILES:
            validate_public_path(path)
            self.assertNotIn('schedules', path)
            self.assertNotIn('input_manifest', path)
            self.assertNotIn('run_manifest', path)

    def test_private_or_manuscript_paths_are_rejected(self):
        for path in ('/tmp/private.csv', '../raw.csv', 'data/raw/input.json',
                     'results/raw/input.csv', 'results/revision/main.tex',
                     'results/paper.pdf'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                validate_public_path(path)

if __name__ == '__main__':
    unittest.main()
