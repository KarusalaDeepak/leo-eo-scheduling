"""Hash an explicit portable aggregate-evidence release allowlist.

Raw inputs, contacts, schedules, manuscripts and reviewer correspondence are
excluded. The enclosing Git commit binds these outputs to the implementation.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_EVIDENCE_FILES = (
    'results/literature_routing/run/manifest.json',
    'results/literature_routing/run/summary.csv',
    'results/literature_routing/verification.json',
    'results/literature_reservations/preregistered_protocol.json',
    'results/literature_reservations/frozen_protocol.json',
    'results/literature_reservations/development_rate_summary.csv',
    'results/literature_reservations/development_workloads.csv',
    'results/literature_reservations/held_out_workloads.csv',
    'results/literature_reservations/held_out_summary.csv',
    'results/literature_reservations/held_out_pairs.csv',
    'results/literature_reservations/solver_diagnostics.csv',
    'results/literature_reservations/archive_replay_check.json',
    'results/literature_reservations/completion.json',
    'results/literature_reservations/validation.json',
    'results/camera_ready_diagnostics/camera_ready_diagnostics.json',
    'results/camera_ready_diagnostics/common_ledger_by_instance.csv',
    'results/camera_ready_diagnostics/full_margin_mechanisms_by_instance.csv',
    'results/reviewer_revision/data_audit.json',
    'results/reviewer_revision/comparison_summary.csv',
    'results/reviewer_revision/paired_statistics.csv',
    'results/reviewer_revision/restricted_plan_optimum.csv',
    'results/weight_calibration/summary.csv',
    'results/weight_calibration/fold_weights.json',
    'results/weight_calibration/paired_group_statistics.csv',
    'results/parameter_robustness_complete_2026-11-02/protocol.json',
    'results/parameter_robustness_complete_2026-11-02/score_fold_configs.json',
    'results/parameter_robustness_complete_2026-11-02/rf_fold_configs.json',
    'results/parameter_robustness_complete_2026-11-02/outer_method_summary.csv',
    'results/parameter_robustness_complete_2026-11-02/paired_racs_rf_evidence.csv',
    'results/parameter_robustness_complete_2026-11-02/stress_factorial_summary.csv',
    'results/parameter_robustness_complete_2026-11-02/deadline_floor_summary.csv',
    'results/parameter_robustness_complete_2026-11-02/priority_band_summary.csv',
    'results/eos_bench_transfer_audit/protocol.json',
    'results/eos_bench_transfer_audit/comparison_summary.csv',
    'results/eos_bench_transfer_audit/paired_statistics.csv',
)
DEFAULT_MANIFEST = ROOT / 'results/camera_ready_diagnostics/publication_manifest.json'

def validate_public_path(relative: str) -> None:
    path = PurePosixPath(relative)
    if path.is_absolute() or '..' in path.parts or path.parts[0] != 'results':
        raise ValueError(f'Nonportable public evidence path: {relative}')
    if path.suffix not in {'.json', '.csv'} or any(
        word in path.parts for word in ('raw', 'data', 'revision', 'manuscripts')
    ):
        raise ValueError(f'Non-aggregate public evidence path: {relative}')

def build_manifest(root: Path = ROOT) -> dict:
    files = []
    for relative in PUBLIC_EVIDENCE_FILES:
        validate_public_path(relative)
        raw = (root / relative).read_bytes()
        text = raw.decode('utf-8')
        if '/Users/' in text or '/home/' in text or 'BEGIN PRIVATE KEY' in text:
            raise ValueError(f'Private host path or key material in {relative}')
        files.append({'path': relative, 'bytes': len(raw),
                      'sha256': hashlib.sha256(raw).hexdigest()})
    return {
        'schema_version': 1,
        'scope': 'Scientific aggregate outputs, protocols and input fingerprints only.',
        'excluded': ['raw inputs', 'contact/observation tables', 'schedules',
                     'manuscripts', 'reviewer correspondence', 'host-specific run manifests'],
        'completion_aggregation': 'Primary percentages are equal-scenario means; pooled rates are separate diagnostics.',
        'field_validation': 'NOT_RUN',
        'source_binding': 'The enclosing Git commit and external release manifest identify the scientific code.',
        'files': files,
    }

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    actual = build_manifest()
    if args.verify:
        expected = json.loads(args.output.read_text())
        if expected != actual:
            raise SystemExit('Scientific aggregate manifest mismatch.')
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(actual, indent=2) + '\n')
    print(f'Scientific aggregate manifest verified/frozen: {len(actual["files"])} allowlisted files.')

if __name__ == '__main__':
    main()
