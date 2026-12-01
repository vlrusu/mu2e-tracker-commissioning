"""Read existing OTS rate tables. This file is sent to remote python on stdin."""
import datetime as dt
import json
import math
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

START = re.compile(r'^\|(?P<time>\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}:\d{2}) (?P<zone>CDT|CST):.*?FEVInterface\.cc:.*?\|\s*(?P<roc>Trk\d{2}_DTC[01]_ROC[0-5])\s*<> Rates:\s*$')
ROW = re.compile(r'^\s*(\d{1,2})\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s*$')
ZONE = ZoneInfo('America/Chicago')


def parse_tables(text, source, host, history=None):
    latest = {}
    pending = None
    for line in text.splitlines():
        match = START.match(line)
        if match:
            pending = None
            uid = match['roc']
            if not uid.startswith('Trk' + host + '_'):
                continue
            offset = -5 if match['zone'] == 'CDT' else -6
            when = dt.datetime.strptime(match['time'], '%d-%b-%Y %H:%M:%S').replace(
                tzinfo=dt.timezone(dt.timedelta(hours=offset)))
            pending = {'uid': uid, 'timestamp': when.timestamp(), 'time': when.isoformat(),
                       'source': source, 'rows': []}
            continue
        if pending is None:
            continue
        match = ROW.match(line)
        if match:
            channel = int(match[1])
            values = list(map(float, match.group(2, 3, 4)))
            if channel != len(pending['rows']) or not all(math.isfinite(v) and v >= 0 for v in values):
                pending = None
                continue
            pending['rows'].append(values)  # CAL, HV, coincidence, all kHz.
            if len(pending['rows']) == 96:
                if history is not None:
                    sums = [sum(row[i] for row in pending['rows']) for i in range(3)]
                    history.setdefault(pending['uid'], {})[pending['timestamp']] = {
                        'timestamp': pending['timestamp'], 'rates_khz': sums}
                old = latest.get(pending['uid'])
                if old is None or pending['timestamp'] >= old['timestamp']:
                    latest[pending['uid']] = pending
                pending = None
        elif line.startswith('|'):
            pending = None
        elif pending['rows'] and line.strip():
            pending = None
    return latest


def collect(host, instance):
    if not re.fullmatch(r'(?:0[1-9]|1[0-8])', host) or instance not in ('ots_trk', 'ots_ops'):
        raise ValueError('Invalid host or OTS instance')
    directory = Path('/home/mu2eshift') / instance / 'Data_tracker/Logs'
    candidates = sorted(directory.glob('otsdaq_quiet_run-mu2e-trk-' + host + '-data.fnal.gov-*.txt'),
                        key=lambda p: p.stat().st_mtime, reverse=True)[:3]
    latest, files, history = {}, [], {}
    for path in candidates:
        size = path.stat().st_size
        with path.open('rb') as stream:
            stream.seek(max(0, size - 8 * 1024 * 1024))
            tail = stream.read(8 * 1024 * 1024)
        files.append({'path': str(path), 'size': size, 'tail_bytes': len(tail)})
        file_history = {}
        for uid, table in parse_tables(tail.decode('utf8', 'replace'), str(path), host, file_history).items():
            if uid not in latest or table['timestamp'] > latest[uid]['timestamp']:
                latest[uid] = table
        for uid, samples in file_history.items():
            for timestamp, sample in samples.items():
                history.setdefault(uid, {}).setdefault(timestamp, sample)
    return {'host': host, 'instance': instance, 'fetched_at': dt.datetime.now(dt.timezone.utc).isoformat(),
            'tables': latest, 'files': files,
            'history': {uid: sorted(samples.values(), key=lambda v: v['timestamp'])
                        for uid, samples in history.items()},
            'scope': 'Complete 96-channel tables from bounded log tails; history is each panel’s summed CAL/HV/coincidence rate.'}


if __name__ == '__main__':
    print(json.dumps(collect(sys.argv[1], sys.argv[2]), allow_nan=False))
