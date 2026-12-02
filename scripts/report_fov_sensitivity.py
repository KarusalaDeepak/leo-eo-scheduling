"""Generate the manuscript's shared-pass RACS rows from both completed sweeps."""
import argparse
import csv
from itertools import product
from pathlib import Path

from run_fov_sensitivity import ANGLES, MODES, POLICIES, PROFILES


def read_grid(folder):
    with (folder/'paired_schedules.csv').open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    indexed = {(r['case'], int(r['full_fov_deg']), float(r['profile']), r['mode'], r['policy']): r
               for r in rows}
    expected = set(product(('three', 'twenty'), ANGLES, PROFILES, MODES, POLICIES))
    if len(rows) != len(expected) or indexed.keys() != expected:
        raise ValueError(f'Incomplete or duplicate sweep: {folder}')
    return indexed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('grid10', type=Path)
    parser.add_argument('grid1', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    grids = [read_grid(args.grid10), read_grid(args.grid1)]
    lines = []
    for name, count in (('three', 3), ('twenty', 20)):
        for angle in ANGLES:
            cells = []
            for grid in grids:
                for profile in PROFILES:
                    row = grid[name, angle, profile, 'shared', 'racs']
                    cells.append(f"{row['direct_only']}/{row['relay_enabled']} ({row['needed']})")
            lines.append(' & '.join([str(count), str(angle), *cells]) + r' \\')
    args.out.write_text(r'\newcommand{\fovSensitivityRows}{%'+'\n'
                        + '\n'.join(lines) + '%\n}\n')


if __name__ == '__main__':
    main()
