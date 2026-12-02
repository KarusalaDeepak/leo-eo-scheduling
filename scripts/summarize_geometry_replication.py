"""Pair on/off results before equally weighting the two release profiles."""
import argparse
from pathlib import Path

import pandas as pd


def summarize(path):
    df = pd.read_csv(path)
    keys = ['source', 'policy', 'stations', 'urgent_fraction']
    metrics = ['completed', 'completion', 'priority_reward', 'priority_fraction',
               'urgent_completed', 'urgent_completion', 'ordinary_completion', 'evaluation_ms']
    expected = pd.MultiIndex.from_product(
        [df.source.unique(), ['batch_racs','batch_margin','batch_earliest','multi_path_racs',
         'multi_path_earliest','multi_path_margin','single_sat_greedy'], [1,2,4,8], [0.,.1], [False,True]],
        names=keys+['isl_enabled'])
    indexed = df.set_index(keys+['isl_enabled'])
    if not indexed.index.is_unique or not indexed.index.sort_values().equals(expected.sort_values()):
        raise ValueError('Incomplete or duplicate regime cells')
    off, on = [indexed.xs(state,level='isl_enabled').sort_index() for state in (False,True)]
    for col in ('tasks','urgent_total'):
        if not off[col].equals(on[col]):
            raise ValueError(f'Unmatched denominator: {col}')
    paired = pd.concat([off[metrics].add_suffix('_off'),on[metrics].add_suffix('_on'),
                        (on[metrics]-off[metrics]).add_suffix('_delta')],axis=1)
    paired.to_csv(path.with_name('isl_paired_results.csv'))
    summary = paired.groupby(level=['source','policy','stations']).mean()
    summary.to_csv(path.with_name('isl_paired_means.csv'))
    print(summary.xs('batch_racs',level='policy').to_string())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results', type=Path)
    summarize(parser.parse_args().results)
