#!/usr/bin/env python3
"""Read cached tracker hardware/PSU maps or a completed run's plane labels."""
import argparse
import csv
import os
import sys
from pathlib import Path


WORKSPACE = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(WORKSPACE))
from tracker_mapping import TrackerMapping

def analysis_dir():
    configured = os.environ.get('MU2E_ANALYSIS_DIR')
    if configured:
        return Path(configured).expanduser()
    return WORKSPACE / 'analysis'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--trk', type=int, help='tracker host number, e.g. 15')
    group.add_argument('--mnid', type=int, help='panel MNID number')
    group.add_argument('--plane', type=int, help='offline plane number; requires --run')
    parser.add_argument('--run', type=int)
    args = parser.parse_args()
    base = analysis_dir()
    snapshot = TrackerMapping()
    station_file = snapshot.path
    stations = {r['station']:[r['station'],r['slot'],r['host'],r['psu']] for r in snapshot.slots}
    def describe(station):
        _, slot, host, psu = stations[station]
        return f'{host}, {psu}, station {station}, slot {slot}'
    if args.trk is not None:
        host = f'mu2e-trk-{args.trk:02d}'
        matches = [s for s, row in stations.items() if row[2] == host]
        if len(matches) != 1:
            parser.error(f'No unique cached mapping for {host}')
        print(describe(matches[0]))
        print(f'Source: {station_file}')
    elif args.mnid is not None:
        matches = [r for r in snapshot.panels if r['mnid'] == args.mnid]
        if len(matches) != 1:
            parser.error(f'MN{args.mnid} is not mapped')
        row = matches[0]
        dtc, roc = row['dtc'], row['roc']
        print(f"MN{args.mnid}: {describe(row['station'])}, DTC{dtc}, ROC{roc}, rc{dtc}{roc}, HV{row['hv_channel']}")
        print(f'Source: {snapshot.path} (packaged snapshot, not live state)')
    else:
        if args.run is None or not 0 <= args.plane < 36:
            parser.error('--plane must be 0..35 and requires --run')
        candidates = [p for p in (base / f'run{args.run}').glob('**/offline_plane_trk_dtc.csv')
                      if not any('driver_smoke' in part for part in p.parts)
                      and list(p.parent.glob('plane_to_plane_deltaT_fits*.png'))]
        if not candidates:
            parser.error('No completed run-specific plane map; reconstruct it from TrkPanelMap and MNIDs')
        path = max(candidates, key=lambda p: p.stat().st_mtime_ns)
        with path.open() as f:
            rows = {int(r['offline_plane']): r for r in csv.DictReader(f)}
        if args.plane not in rows:
            parser.error('Requested plane missing from the saved map')
        row = rows[args.plane]
        label = row.get('hardware') or f"{row['trk']}/DTC{row['dtc']}"
        print(f'Offline plane {args.plane}: {label}; MNIDs {row["mnids"]}')
        host = 'mu2e-' + label.split('/')[0].replace('trk', 'trk-')
        for station, values in stations.items():
            if values[2] == host:
                print('Workbook PSU lookup: ' + describe(station))
        print(f'Run-map source: {path}')


if __name__ == '__main__':
    main()
