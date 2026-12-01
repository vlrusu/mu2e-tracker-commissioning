#!/usr/bin/env python3
"""Prepare values-only OTS CSV; does not contact OTS or hardware.

table.json: {"name":"SubsystemTrackerChannelsTable","version":10,
 "headers":[...], "rows":[{column:value,...},...]}
evidence.json: {"target":"Trk15_DTC0","threshold_khz":10,
 "measured_at":"2026-09-29T11:52:26-05:00","source":"verified Read Rates",
 "roc_groups":{"0":"MN108"},
 "rates":[{"roc":0,"channel":1,"total_khz":85.711},...]}
Supply only verified ROC mappings and rate records from the named DTC.
Missing channels are preserved and reported as unmeasured.
"""
import argparse
import copy
import csv
import io
import json
import math
from pathlib import Path


def prepare(table, evidence):
    assert table['name'] == 'SubsystemTrackerChannelsTable'
    headers, rows = table['headers'], table['rows']
    assert len(headers) == len(set(headers))
    assert {'GroupID', 'ChannelUID', 'Channel', 'Enabled'} <= set(headers)
    assert all(set(r) == set(headers) for r in rows)
    assert evidence['target'] and evidence['measured_at'] and evidence['source']
    threshold = float(evidence['threshold_khz'])
    assert math.isfinite(threshold) and threshold >= 0
    groups = evidence['roc_groups']
    assert groups and len(set(groups.values())) == len(groups)
    assert all(str(int(k)) == k and 0 <= int(k) <= 5 for k in groups)
    lookup = {}
    uids = set()
    for i, row in enumerate(rows):
        key = (row['GroupID'], int(row['Channel']))
        assert key not in lookup and row['ChannelUID'] not in uids
        lookup[key] = i
        uids.add(row['ChannelUID'])
    edited = copy.deepcopy(rows)
    seen, changes, already_off = set(), [], []
    for rate in evidence['rates']:
        roc, channel = rate['roc'], rate['channel']
        assert type(roc) is int and type(channel) is int and 0 <= channel <= 95
        assert str(roc) in groups and (roc, channel) not in seen
        seen.add((roc, channel))
        khz = float(rate['total_khz'])
        assert math.isfinite(khz) and khz >= 0
        i = lookup[(groups[str(roc)], channel)]
        assert rows[i]['Enabled'] in ('Yes', 'No')
        if khz <= threshold:
            continue
        info = {'roc': roc, 'group': groups[str(roc)], 'channel': channel,
                'uid': rows[i]['ChannelUID'], 'total_khz': khz}
        if rows[i]['Enabled'] == 'No':
            already_off.append(info)
        else:
            edited[i]['Enabled'] = 'No'
            changes.append(info)
    assert seen, 'No rate measurements supplied'
    diffs = [(i,h) for i,(a,b) in enumerate(zip(rows,edited))
             for h in headers if a[h] != b[h]]
    assert len(diffs) == len(changes) and all(h == 'Enabled' for i,h in diffs)
    coverage = {roc: {'measured': sum((int(roc),ch) in seen for ch in range(96)),
                     'missing_channels': [ch for ch in range(96) if (int(roc),ch) not in seen]}
                for roc in groups}
    return edited, {'target': evidence['target'], 'source': evidence['source'],
                    'measured_at': evidence['measured_at'], 'threshold_khz':threshold,
                    'baseline_version': table['version'], 'row_count':len(rows),
                    'changes':changes, 'already_disabled_above_threshold':already_off,
                    'coverage':coverage}


def serialize(headers, rows):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL, lineterminator='\n')
    writer.writerows([[r[h] for h in headers] for r in rows])
    result = stream.getvalue()
    assert list(csv.reader(io.StringIO(result))) == [[r[h] for h in headers] for r in rows]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('table', type=Path)
    parser.add_argument('evidence', type=Path)
    parser.add_argument('output_dir', type=Path)
    args = parser.parse_args()
    table = json.loads(args.table.read_text())
    evidence = json.loads(args.evidence.read_text())
    edited, report = prepare(table, evidence)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, content in [('original.csv',serialize(table['headers'],table['rows'])),
                          ('edited.csv',serialize(table['headers'],edited)),
                          ('changes.json',json.dumps(report,indent=2)+'\n')]:
        with (args.output_dir/name).open('x') as out:
            out.write(content)
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
