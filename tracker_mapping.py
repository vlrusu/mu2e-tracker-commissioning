"""Authoritative packaged tracker assignments and derived runtime profiles.

These are dated mapping snapshots, never a claim of current hardware verification.
"""
from pathlib import Path
import csv
import hashlib
import io
import json
import re
import sys
from psu_ssh import normalize_ssh, validate_hostname

ROOT = Path(__file__).resolve().parent
DEFAULT_MAPPING = ROOT / 'station_mapping.json'


class TrackerMapping:
    def __init__(self, path=DEFAULT_MAPPING):
        self.path = Path(path).resolve()
        content = self.path.read_bytes()
        self.sha256 = hashlib.sha256(content).hexdigest()
        self.raw = json.loads(content)
        self.slots, self.panels = [], []
        for slot in self.raw['slots']:
            identity = dict(slot=slot['slot'], station=int(slot['sheet']),
                            host=slot['machine'], psu=slot['psu'])
            if (type(identity['slot']) is not int or not 0 <= identity['slot'] < 18
                    or not 0 <= identity['station'] < 18
                    or not re.fullmatch(r'mu2e-trk-(?:0[1-9]|1[0-8])', identity['host'])
                    or not re.fullmatch(r'mu2e-trk-psu(?:[0-9]|1[0-7])', identity['psu'])):
                raise ValueError('Invalid slot/station/tracker/PSU identity in station_mapping.json')
            self.slots.append(identity)
            for row in slot['rows']:
                match = re.fullmatch(r'MN\s*(\d+)', str(row.get('panel', '')).strip(), re.I)
                if not match:
                    continue  # Workbook separators, notes and empty rows.
                record = dict(identity, mnid=int(match[1]), panel='MN%03d' % int(match[1]),
                              production_station=identity['station'], dtc=row.get('DTC'),
                              roc=row.get('ROC link'), hv_channel=row.get('HV Channel'),
                              lv_channel=row.get('LV'), geography=row.get('Geography'))
                for key, limit in [('dtc', 2), ('roc', 6), ('hv_channel', 12)]:
                    if type(record[key]) is not int or not 0 <= record[key] < limit:
                        raise ValueError('Invalid %s for %s in station_mapping.json' % (key, record['panel']))
                self.panels.append(record)
        self.slots.sort(key=lambda r: r['slot'])
        self.panels.sort(key=lambda r: r['mnid'])
        if len(self.slots) != 18 or any(len({r[key] for r in self.slots}) != 18
                                       for key in ('slot', 'station', 'host', 'psu')):
            raise ValueError('Mapping must uniquely identify all 18 slots, stations, hosts and PSUs')
        if (len(self.panels) != 216 or len({r['mnid'] for r in self.panels}) != 216
                or len({(r['psu'], r['hv_channel']) for r in self.panels}) != 216
                or len({(r['host'], r['dtc'], r['roc']) for r in self.panels}) != 216):
            raise ValueError('Mapping must uniquely cover 216 panels, PSU/HV channels and DTC/ROC links')

    def provenance(self):
        return dict(source=str(self.path), sha256=self.sha256,
                    description='Authoritative packaged mapping snapshot; not live cabling verification',
                    source_workbook=self.raw.get('source_workbook'),
                    psu_mapping_provenance=self.raw.get('psu_mapping_provenance'),
                    geography_corrections=self.raw.get('geography_corrections'))


def load_connections(path, mapping=None):
    """Resolve the PSU-keyed transport/calibration profile before any hardware IO."""
    mapping = mapping or TrackerMapping()
    path = Path(path).resolve()
    profile = json.loads(path.read_text())
    if set(profile) != {'psus', 'ssh', 'trip_reset_guards'} or not isinstance(profile['psus'], dict) or not profile['psus']:
        raise ValueError('Expected a PSU-keyed psu-connections.json profile, without station/slot fields')
    ssh = normalize_ssh(profile['ssh'])
    policy = Path(profile['trip_reset_guards'])
    if policy.is_absolute() or '..' in policy.parts:
        raise ValueError('Trip-reset policy must be relative to the connection profile')
    policy = (path.parent / policy).resolve()
    if not policy.is_relative_to(path.parent):
        raise ValueError('Trip-reset policy must stay beside the connection profile')
    sys.path.insert(0,str(ROOT/'LVHVBox/Client'))
    from TripResetGuards import load_trip_reset_guards
    rules = load_trip_reset_guards(policy)
    channels = {(r['psu'].removeprefix('mu2e-trk-'),r['hv_channel']):r['mnid'] for r in mapping.panels}
    for rule in rules['blocked']:
        for channel in rule['channels']:
            if (rule['psu'],channel) not in channels:
                raise ValueError('Trip-reset rule is not in station_mapping.json')
        panel = re.fullmatch(r'MN(\d+)',rule['label'])
        if panel and (len(rule['channels']) != 1 or channels[(rule['psu'],rule['channels'][0])] != int(panel[1])):
            raise ValueError('Trip-reset panel label disagrees with station_mapping.json')
    identities = {r['psu'].removeprefix('mu2e-trk-'):r for r in mapping.slots}
    connections = []
    endpoints = set()
    for name, options in profile['psus'].items():
        if name not in identities or set(options) != {'hostname', 'port', 'tunnel', 'calibration'}:
            raise ValueError('Unknown PSU or invalid connection settings: ' + name)
        if type(options['port']) is not int or not 1 <= options['port'] <= 65535 or type(options['tunnel']) is not bool:
            raise ValueError('Invalid port/tunnel settings for ' + name)
        hostname = validate_hostname(options['hostname'])
        endpoint = (hostname.casefold(),options['port'])
        if endpoint in endpoints:
            raise ValueError('Duplicate PSU hostname/server-port endpoint')
        endpoints.add(endpoint)
        calibration = Path(options['calibration'])
        if calibration.is_absolute() or '..' in calibration.parts:
            raise ValueError('Calibration paths must be relative to the connection profile')
        calibration = (path.parent / calibration).resolve()
        if not calibration.is_relative_to(path.parent) or not calibration.is_file():
            raise ValueError('Missing or external calibration for ' + name)
        identity = identities[name]
        connections.append(dict(slot=identity['slot'], station=identity['station'], host=name,
                                port=options['port'], tunnel=options['tunnel'], calibration=str(calibration),
                                trip_reset_guards=str(policy),hostname=hostname,ssh=ssh))
    return {'connections':sorted(connections, key=lambda r:r['slot'])}


def compatibility_csvs(mapping):
    """C++ analysis still consumes CSVs: these are generated views, never inputs."""
    def render(rows, header=None):
        output = io.StringIO(newline='')
        if header is None:
            output.write('# Generated from station_mapping.json by tracker_mapping.py; do not edit.\n')
        writer = csv.writer(output, lineterminator='\n')
        if header:
            writer.writerow(header)
        writer.writerows(rows)
        return output.getvalue()
    panels = mapping.panels
    return {
        'station_slot_host_from_excel.csv':render([[r[k] for k in ('station','slot','host','psu')]
                                                   for r in sorted(mapping.slots,key=lambda r:r['station'])]),
        'mnid_station_map_from_excel.csv':render([[r['mnid'],r['station']] for r in panels]),
        'mnid_rc_map_from_excel.csv':render([[r['mnid'],r['dtc'],r['roc'],'rc%d%d'%(r['dtc'],r['roc'])] for r in panels]),
        'mnid_hv_channel_map_from_excel.csv':render([[r['mnid'],r['hv_channel']] for r in panels]),
        'hv_trip_check/panel_hv_map.csv':render([[r['mnid'],r['psu'],r['hv_channel']] for r in panels],
                                              ['mnid','psu','channel']),
    }


def sync_csvs(analysis, mapping, *, write=False):
    stale = []
    for name, content in compatibility_csvs(mapping).items():
        path = analysis / name
        if path.is_symlink() or not path.resolve().is_relative_to(analysis.resolve()):
            raise ValueError('Generated mapping path must stay inside analysis: ' + name)
        if not path.is_file() or path.read_bytes() != content.encode():
            stale.append(name)
            if write:
                path.parent.mkdir(parents=True,exist_ok=True)
                temporary = path.with_name('.'+path.name+'.mapping.tmp')
                with temporary.open('xb') as output:
                    output.write(content.encode())
                temporary.replace(path)
    return stale
