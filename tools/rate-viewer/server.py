#!/usr/bin/env python3
"""Laptop-only OTS log viewer. No hardware/macros/configuration endpoints."""
import argparse
import concurrent.futures
import datetime as dt
import json
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parents[1]))
from tracker_mapping import TrackerMapping


def viewer_mapping():
    snapshot=TrackerMapping()
    historical=json.loads((ROOT/'offline-plane-snapshot.json').read_text())
    old={r['host']:r for r in historical['stations']}
    stations=[]
    for identity in sorted(snapshot.slots,key=lambda r:r['host']):
        host=identity['host'].rsplit('-',1)[1]
        dtcs={}
        for dtc in range(2):
            panels={str(r['roc']):r['mnid'] for r in snapshot.panels
                    if r['slot']==identity['slot'] and r['dtc']==dtc}
            previous=old.get(host,{}).get('dtcs',{}).get(str(dtc),{})
            # Run-derived offline plane labels apply only to the same panel set.
            plane=previous.get('plane') if previous.get('panels')==panels else None
            dtcs[str(dtc)]=dict(panels=panels,plane=plane)
        stations.append(dict(host=host,station=identity['station'],slot=identity['slot'],
                             psu=identity['psu'],dtcs=dtcs))
    return dict(numbering=historical['numbering'],sources=[str(snapshot.path),
                str(ROOT/'offline-plane-snapshot.json')],stations=stations)


MAPPING = viewer_mapping()
POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2)
LOCK = threading.Lock()
INFLIGHT = {}
CACHE = {}


def merge_history(previous, current):
    """Keep measured samples, deduplicate timestamps, and retain the latest six hours."""
    merged = {}
    for source in (previous.get('history', {}), current.get('history', {})):
        for uid, samples in source.items():
            for sample in samples:
                merged.setdefault(uid, {})[sample['timestamp']] = sample
    newest = max((t for samples in merged.values() for t in samples), default=0)
    return {uid: [samples[t] for t in sorted(samples) if t >= newest - 6 * 3600]
            for uid, samples in merged.items()}


def fetch(host, instance):
    command = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
               '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
               '-J', 'mu2eshift@mu2egateway01.fnal.gov',
               'mu2eshift@mu2e-cfo-01.fnal.gov',
               'ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
               f'mu2e-trk-{host}-data.fnal.gov', 'python3', '-', host, instance]
    result = subprocess.run(command, input=(ROOT / 'remote_reader.py').read_text(),
                            text=True, capture_output=True, timeout=35)
    if result.returncode:
        raise RuntimeError('SSH log read failed: ' + result.stderr.strip()[-600:])
    data = json.loads(result.stdout)
    if data.get('host') != host or data.get('instance') != instance:
        raise RuntimeError('Log response identity mismatch')
    directory = ROOT / 'cache'
    directory.mkdir(exist_ok=True)
    path = directory / f'{instance}-trk{host}.json'
    with LOCK:
        previous = CACHE.get((host, instance), (0, {}))[1]
    if not previous and path.exists():
        previous = json.loads(path.read_text())
    data['history'] = merge_history(previous, data)
    with LOCK:
        CACHE[(host, instance)] = (time.monotonic(), data)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, allow_nan=False))
    temp.replace(path)
    return data


def get_rates(host, instance, refresh=False):
    key = (host, instance)
    with LOCK:
        cached = CACHE.get(key)
        if cached and not refresh and time.monotonic() - cached[0] < 20:
            return cached[1]
        future = INFLIGHT.get(key)
        if future is None or future.done():
            future = POOL.submit(fetch, host, instance)
            INFLIGHT[key] = future
    try:
        return future.result(timeout=38)
    except Exception as exc:
        with LOCK:
            cached = CACHE.get(key)
        path = ROOT / 'cache' / f'{instance}-trk{host}.json'
        data = cached[1] if cached else (json.loads(path.read_text()) if path.exists() else None)
        if data:
            return dict(data, cached=True, error=str(exc),
                        failed_at=dt.datetime.now(dt.timezone.utc).isoformat())
        raise


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, payload, content_type='application/json; charset=utf-8'):
        data = payload if isinstance(payload, bytes) else json.dumps(payload, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        parsed = urlparse(self.path)
        # Prevent other websites from using a browser to trigger SSH reads.
        if parsed.path.startswith('/api/') and self.headers.get('Sec-Fetch-Site') == 'cross-site':
            return self.reply(403, {'error': 'Local viewer requests only'})
        try:
            if parsed.path == '/':
                return self.reply(200, (ROOT / 'index.html').read_bytes(), 'text/html; charset=utf-8')
            if parsed.path == '/api/stations':
                return self.reply(200, MAPPING)
            if parsed.path == '/api/rates':
                query = parse_qs(parsed.query)
                host = query.get('host', ['01'])[0]
                instance = query.get('instance', ['ots_trk'])[0]
                if not re.fullmatch(r'(?:0[1-9]|1[0-8])', host) or instance not in ('ots_trk', 'ots_ops'):
                    return self.reply(400, {'error': 'Invalid tracker or instance'})
                return self.reply(200, get_rates(host, instance, query.get('refresh') == ['1']))
            return self.reply(404, {'error': 'Not found'})
        except Exception as exc:
            return self.reply(502, {'error': str(exc)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8768)
    args = parser.parse_args()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    print(f'Tracker rate viewer: http://127.0.0.1:{args.port} (Ctrl-C to stop)', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        POOL.shutdown(wait=False, cancel_futures=True)


if __name__ == '__main__':
    main()
