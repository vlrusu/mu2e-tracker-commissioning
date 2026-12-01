#!/usr/bin/env python3
"""Print saved Gaussian means for runs, excluding driver smoke-test outputs."""
import argparse
import csv
import math
from pathlib import Path
from lookup_hardware import analysis_dir


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', nargs='+', type=int)
    args = parser.parse_args()
    data = []
    for run in args.runs:
        candidates = [p for p in (analysis_dir() / f'run{run}').glob('**/plane_to_plane_deltaT_fits*.csv')
                      if not any('driver_smoke' in part for part in p.parts)
                      and p.with_suffix('.png').is_file()]
        if not candidates:
            parser.error(f'No completed fit table for run {run}')
        path = max(candidates, key=lambda p: p.stat().st_mtime_ns)
        with path.open() as f:
            rows = list(csv.DictReader(f))
        pairs = [(int(r['plane_x']), int(r['plane_y'])) for r in rows]
        if len(set(pairs)) != len(pairs):
            parser.error(f'Duplicate plane pairs in {path}')
        data.append(dict(zip(pairs, rows)))
        print(f'Run {run}: {path}')
    print('\nGaussian means [ns], first plane minus second. Dominant-peak fits may hide additional peaks.\n')
    print('| Planes | ' + ' | '.join(map(str, args.runs)) + ' |')
    print('|---|' + '---:|' * len(args.runs))
    for pair in sorted(set().union(*(d.keys() for d in data))):
        values = []
        for d in data:
            row = d.get(pair)
            val = float(row['fit_mean']) if row else float('nan')
            values.append(f'{val:+.2f}' if math.isfinite(val) else '—')
        print(f'| {pair[0]}−{pair[1]} | ' + ' | '.join(values) + ' |')


if __name__ == '__main__':
    main()
