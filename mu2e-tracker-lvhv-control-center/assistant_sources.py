"""Mu2e evidence reads and scoped panel-note updates; no hardware commands."""
import datetime
import fnmatch
import json
from pathlib import Path
import re
import subprocess

from assistant_core import post_json
from assistant_run_hv import ARCHIVE_READER, query_current_hv, query_run_hv

ROOT = Path(__file__).resolve().parents[1]
PANEL_ORIGIN = "https://mu2e-panel-register.vadim-l-rusu.chatgpt.site"


def private_local_path(path):
    # Keep the existing API/Site credentials and local development state out of
    # model-readable files. The tools never execute files or shell commands.
    names=[part.casefold() for part in path.parts]
    return any(name.startswith('.') or name in ('secrets','__pycache__','node_modules')
               or any(word in name for word in ('password','credential','private_key','id_rsa','id_ed25519'))
               or name.endswith(('.pem','.key','.p12','.pfx','.pgpass')) for name in names)

# This program is fixed application code, never model-generated code. Inputs are
# validated enums and a literal search string; no remote path/command tool exists.
OTS_READER = r'''
from pathlib import Path
import datetime, json, subprocess, urllib.request, xml.etree.ElementTree as ET
base = Path('/home/mu2eshift') / args['instance']
data = base / ('Data_' + args['subsystem'])
out = {'checked_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
       'instance': args['instance'], 'subsystem': args['subsystem'],
       'persisted_groups_path': str(data/'ServiceData/ActiveTableGroups.cfg'),
       'provenance': 'Read now over SSH; dumps are named transition snapshots, not live hardware readback.',
       'binary_identity': 'Loaded binary revision not verified'}
try:
    out['persisted_groups'] = (data/'ServiceData/ActiveTableGroups.cfg').read_text()[:12000]
except OSError:
    out['persisted_groups_error'] = 'Persisted active groups unavailable'
try:
    root = ET.parse(data/'XDAQConfigurations/otsConfiguration_CMake_Run.xml').getroot()
    gateways = [(c.attrib['url'], a.attrib['id']) for c in root.iter()
                if c.tag.split('}')[-1] == 'Context' for a in c
                if a.attrib.get('class') == 'ots::GatewaySupervisor']
    if len(gateways) != 1:
        raise ValueError('Gateway must be unique')
    url, lid = gateways[0]
    with urllib.request.urlopen(url.rstrip('/')+'/urn:xdaq-application:lid='+lid+'/Request?RequestType=getCurrentState', timeout=8) as response:
        state = ET.fromstring(response.read(200000))
    out['gateway'] = url
    out['state'] = {n.tag: n.attrib.get('value') for n in state.iter()
                    if n.tag in ('current_state','run_number','in_transition','active_fsmName','active_fsmStatus')}
except Exception:
    out['state_error'] = 'Current OTS Gateway state unavailable or ambiguous'
query = args['query'].casefold()
allowed = ('ROCInterfaceTable','DTCInterfaceTable','SubsystemTrackerChannelsTable',
           'ARTDAQ','TriggerConfigTable','CFOInterfaceTable','FESupervisorTable')
secret_words = ('password','passwd','secret','token','cookie','credential','api_key')
def safe(row):
    if any(any(s in str(v).lower() for s in secret_words) for k,v in row.items() if k.lower() in ('name','parameter','parametername','key')):
        return {'redacted': 'Credential-related parameter omitted'}
    return {k: ('[redacted]' if any(s in k.lower() for s in secret_words) else v) for k,v in row.items()}
out['transition_snapshots'] = []
for pattern in ('ConfigTransitionSystemDump*', 'RunTransitionSystemDump*'):
    files = [p for p in (data/'Logs').glob(pattern) if p.is_file()]
    if not files:
        continue
    path = max(files, key=lambda p:p.stat().st_mtime)
    item = {'path':str(path), 'mtime':datetime.datetime.fromtimestamp(path.stat().st_mtime,datetime.timezone.utc).isoformat()}
    try:
        if path.stat().st_size > 50000000:
            raise ValueError('Dump too large')
        text = path.read_text()
        dump,_ = json.JSONDecoder().raw_decode(text[text.index('{'):])
        item.update(groups=dump.get('groups'),dump_time=dump.get('dump_time_formatted'))
        tables = dump.get('tables',{})
        item['table_names'] = [k for k in tables if k.startswith(allowed)]
        matches = []
        for name in item['table_names']:
            for row in tables[name].get('DATA_SET',[]):
                row = safe(row)
                if query and (query in name.casefold() or query in json.dumps(row).casefold()):
                    matches.append({'table':name,'row':row})
        item['total_matches'] = len(matches)
        item['matches'] = matches[:60]
        item['truncated'] = len(matches)>60
    except Exception:
        item['error'] = 'Transition snapshot unavailable or unrecognized'
    out['transition_snapshots'].append(item)
out['configuration_file_matches'] = []
if query:
    paths = list((base/'srcs/mu2e-trig-config/core').rglob('trigTrk*.fcl'))
    paths += list((data/'ARTDAQConfigurations').glob('*_flattened.fcl'))
    for path in sorted(paths)[:100]:
        if not path.is_file() or path.stat().st_size > 2000000:
            continue
        lines = path.read_text(errors='replace').splitlines()
        indices = [i for i,line in enumerate(lines) if query in line.casefold()]
        if not indices:
            continue
        snippets = []
        for index in indices[:8]:
            snippets.append({'line':index+1,'text':'\n'.join(line for line in lines[max(0,index-2):index+7] if not any(s in line.lower() for s in secret_words))})
        out['configuration_file_matches'].append({'path':str(path),'mtime':datetime.datetime.fromtimestamp(path.stat().st_mtime,datetime.timezone.utc).isoformat(),
            'provenance':'Deployed source or generated configuration file; actual running process FHiCL not verified',
            'matches':snippets,'total_matches':len(indices)})
        if len(out['configuration_file_matches']) >= 12:
            break
out['deployed_source'] = []
for name in ('otsdaq','otsdaq-mu2e-tracker','otsdaq-mu2e','mu2e-trig-config'):
    p = base/'srcs'/name
    revision = subprocess.run(['git','-C',str(p),'rev-parse','HEAD'],capture_output=True,text=True,timeout=5)
    status = subprocess.run(['git','-C',str(p),'status','--porcelain','--untracked-files=no'],capture_output=True,text=True,timeout=5)
    out['deployed_source'].append({'path':str(p),'head':revision.stdout.strip() if revision.returncode==0 else None,'tracked_dirty':bool(status.stdout) if status.returncode==0 else None})
print(json.dumps(out))
'''


class Sources:
    def __init__(self, service_token="", read_token="", ssh_target="mu2eshift@mu2e-cfo-01.fnal.gov",
                 ssh_jump="mu2eshift@mu2egateway01.fnal.gov", runner=subprocess.run, local_root=None, panel_key_store=None, panel_backend=None, psu_connections=None):
        self.service_token, self.read_token = service_token, read_token
        self.ssh_target, self.ssh_jump, self.runner = ssh_target, ssh_jump, runner
        self.local_root=Path(local_root if local_root is not None else Path.cwd()).resolve()
        self.panel_key_store=panel_key_store
        self.psu_connections=psu_connections
        from panel_database import PanelDatabase
        self.panel_backend=panel_backend if panel_backend is not None else PanelDatabase(runner=runner)

    def _local_path(self, name):
        if not isinstance(name,str) or not name or Path(name).is_absolute() or private_local_path(Path(name)):
            raise ValueError('Select a nonprivate file relative to the current folder')
        relative=Path(name)
        if '..' in relative.parts:
            raise ValueError('File must stay inside the current folder')
        resolved=(self.local_root/relative).resolve()
        if not resolved.is_relative_to(self.local_root) or private_local_path(resolved.relative_to(self.local_root)):
            raise ValueError('File must stay inside the current folder and cannot target a private file')
        return resolved

    def list_local_files(self, pattern):
        if not isinstance(pattern,str) or not pattern or len(pattern)>200 or '/' in pattern or '\\' in pattern or pattern in ('.','..'):
            raise ValueError('Use a filename pattern such as *.json within the current folder')
        entries=[]
        try:
            for path in sorted(self.local_root.iterdir(),key=lambda p:p.name.casefold()):
                if private_local_path(Path(path.name)) or not fnmatch.fnmatchcase(path.name.casefold(),pattern.casefold()):
                    continue
                try:
                    target=self._local_path(path.name)
                    if not target.is_file() and not target.is_dir():
                        continue
                    info=target.stat()
                    entries.append(dict(name=path.name,kind='directory' if target.is_dir() else 'file',
                        bytes=info.st_size if target.is_file() else None,
                        modified_at_utc=datetime.datetime.fromtimestamp(info.st_mtime,datetime.timezone.utc).isoformat()))
                except (ValueError,OSError):
                    continue
        except OSError:
            raise RuntimeError('Cannot list the current folder; check local filesystem access') from None
        return dict(folder=str(self.local_root),pattern=pattern,entries=entries[:300],
                    total_matches=len(entries),truncated=len(entries)>300,
                    checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    source='Read-only listing of the desktop app working folder; hidden/private files omitted')

    def read_local_file(self, path):
        selected=self._local_path(path)
        allowed=('.json','.md','.txt','.csv','.tsv','.yaml','.yml','.toml','.cfg','.py','.sh','.command')
        if selected.suffix.casefold() not in allowed or not selected.is_file():
            raise ValueError('Select a text/configuration file in the current folder')
        try:
            with selected.open('rb') as stream:
                content=stream.read(100001)
            if len(content)>100000:
                raise ValueError('File exceeds the 100 KB text-read limit')
            text=content.decode('utf-8')
            # Refuse likely secret-bearing content rather than passing values
            # through model output. Operational JSON profiles contain no secrets.
            if re.search(r'(?i)\b(?:sk-(?:proj-)?[a-z0-9_-]{12,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY)',text) or re.search(r'''(?im)(?:^\s*|[{,]\s*)["']?(?:OPENAI_API_KEY|password|passwd|access_token|refresh_token|service_token|api_key|client_secret)["']?\s*[:=]''',text):
                raise ValueError('File appears to contain credentials; contents are not available to the assistant')
        except (OSError,UnicodeError):
            raise RuntimeError('Cannot read this file as local UTF-8 text') from None
        return dict(folder=str(self.local_root),path=str(selected),text=text,
                    checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    source='Read-only local file contents; reading does not load, activate or apply configuration')

    def run_times(self, run):
        if type(run) is not int or not 0 < run <= 2147483647:
            raise ValueError('Invalid run number')
        command=['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=10']
        if self.ssh_jump:
            command += ['-J',self.ssh_jump]
        command += ['mu2eshift@mu2e-dl-01.fnal.gov','python3',
                    '/home/mu2eshift/ots_trk/run_times.py',str(run),'--utc','--json']
        try:
            result=self.runner(command,text=True,capture_output=True,timeout=40)
            if result.returncode:
                raise RuntimeError('Read-only PostgreSQL run-time lookup failed; check dl-01 SSH/database access or the run number')
            return json.loads(result.stdout)
        except subprocess.TimeoutExpired:
            raise RuntimeError('Read-only PostgreSQL run-time lookup timed out') from None

    def archive_voltages(self, start, end):
        from assistant_run_hv import timestamp
        if timestamp(end) <= timestamp(start):
            raise ValueError('Invalid HV archive interval')
        return self._archive_query({'start':start,'end':end})

    def archive_voltage_history(self, start, end, channels):
        from assistant_run_hv import timestamp
        interval=timestamp(end)-timestamp(start)
        if not datetime.timedelta(0)<interval<=datetime.timedelta(days=7):
            raise ValueError('Invalid HV history interval')
        if not isinstance(channels,list) or not 1<=len(channels)<=6:
            raise ValueError('Select one to six archive channels')
        for pair in channels:
            if not isinstance(pair,(tuple,list)) or len(pair)!=2 or any(type(v) is not int for v in pair) or not (0<=pair[0]<18 and 0<=pair[1]<12):
                raise ValueError('Invalid archive channel')
        if len({tuple(pair) for pair in channels})!=len(channels):
            raise ValueError('Duplicate archive channel')
        return self._archive_query(dict(start=start,end=end,mode='history',channels=channels))

    def _archive_query(self, args, reader=ARCHIVE_READER):
        code='args = '+repr(args)+'\n'+reader
        # Reuse the established read-only archive query route. sudo supplies
        # permission to read the existing protected libpq file; no hardware IO.
        import sys
        sys.path.insert(0,str(ROOT))
        from psu_ssh import ssh_command,configured_psu
        transport=configured_psu('psu7') if self.psu_connections is None else self.psu_connections.get('psu7')
        if transport is None:
            raise ValueError('PSU7 archive transport is absent from the selected connection profile')
        command=ssh_command(transport,options=['-T','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=2'],
                            remote=['sudo','-n','python3','-'])
        try:
            result=self.runner(command,input=code,text=True,capture_output=True,timeout=65)
            if result.returncode:
                raise RuntimeError('Read-only HV archive lookup failed; check PSU7 SSH/service-credential access')
            value=json.loads(result.stdout)
            if value.get('error'):
                raise RuntimeError(value['error'])
            return value
        except subprocess.TimeoutExpired:
            raise RuntimeError('Read-only HV archive lookup timed out') from None

    def read_run_hv(self, run, instance, threshold_v):
        return query_run_hv(self,run,instance,threshold_v)

    def read_current_hv(self, threshold_v):
        return query_current_hv(self,threshold_v)

    def read_hv_history(self, mnids, start_utc, end_utc, threshold_v):
        from assistant_hv_history import query_hv_history
        return query_hv_history(self,mnids,start_utc,end_utc,threshold_v)

    def describe_archive(self):
        from assistant_archive_sql import describe_archive
        return describe_archive(self)

    def query_archive_sql(self, sql, max_rows):
        from assistant_archive_sql import query_archive
        return query_archive(self,sql,max_rows)

    def lookup_mapping(self, query):
        import sys
        sys.path.insert(0,str(ROOT))
        from tracker_mapping import TrackerMapping
        mapping=TrackerMapping(ROOT/'station_mapping.json')
        terms=query.lower().split()
        rows=[r for r in mapping.panels if all(term in json.dumps(r).lower() for term in terms)]
        return dict(mapping.provenance(), matches=rows[:216],
                    host_psu_mapping={'rows':mapping.slots})

    def read_ots(self, instance, subsystem, query):
        if instance not in ('ots_trk','ots_ops') or subsystem not in ('tracker','trigger','cfo','shift'):
            raise ValueError('Unknown OTS instance/subsystem')
        if not isinstance(query,str) or len(query)>200:
            raise ValueError('OTS search must be at most 200 characters')
        args = {'instance':instance,'subsystem':subsystem,'query':query}
        code = 'args = '+repr(args)+'\n'+OTS_READER
        command = ['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=10',
                   '-o','ServerAliveInterval=5','-o','ServerAliveCountMax=2']
        if self.ssh_jump:
            command += ['-J',self.ssh_jump]
        if not self.ssh_target or self.ssh_target.startswith('-'):
            raise ValueError('Invalid configured SSH target')
        command += [self.ssh_target,'python3','-']
        try:
            result = self.runner(command,input=code,text=True,capture_output=True,timeout=55)
            if result.returncode:
                raise RuntimeError('Read-only OTS SSH request failed; check VPN/Kerberos/SSH access')
            return json.loads(result.stdout)
        except subprocess.TimeoutExpired:
            raise RuntimeError('Read-only OTS SSH request timed out') from None

    def panel(self, name, args):
        if name not in ('search_panels','get_panel'):
            raise ValueError('Only read-only Panel Register tools are available')
        if self.panel_backend is not None:
            return self.panel_backend.panel(name,args)
        return self._panel_request('/api/app-read',name,args)

    def _panel_key(self):
        if not self.read_token and self.panel_key_store is not None:
            self.read_token=self.panel_key_store.load() or ''
        if not self.service_token or not self.read_token:
            raise RuntimeError('Panel Register app access is not connected. Use Connect panel notes once to save an app key. The connected Codex plugin is a separate login.')
        return self.read_token

    def _panel_request(self,path,name,args):
        token=self._panel_key()
        try:
            result = post_json(PANEL_ORIGIN+path, {'name':name,'arguments':args}, {
                'OAI-Sites-Authorization':'Bearer '+self.service_token,
                'Authorization':'Bearer '+token}, timeout=25)
        except RuntimeError as error:
            if 'HTTP 401' in str(error) or 'HTTP 403' in str(error):
                raise RuntimeError('Panel access was rejected. The saved key may be expired/revoked, or private Site access may need renewal. Use Connect panel notes to replace the key.') from None
            raise
        if 'error' in result:
            raise RuntimeError('Panel Register access was rejected; reconnect the app')
        return result

    def update_panel_note(self,**arguments):
        from panel_keychain import panel_key_scope
        from panel_note_update import validate_note_update
        args=validate_note_update(arguments)
        if self.panel_backend is not None:
            return self.panel_backend.update_panel_note(**args)
        if panel_key_scope(self._panel_key())!='read/write':
            raise RuntimeError('This Panel Register key is read-only. Create a read/write key or 7-day read/write grant on App access and pair it using Connect panel notes.')
        before=self.panel('get_panel',{'mnid':args['mnid']}).get('result',{})
        if str(before.get('mnid'))!=args['mnid'] or type(before.get('version')) is not int:
            raise RuntimeError('Current panel record unavailable; no save attempted')
        if before['version']!=args['expected_version']:
            raise ValueError('Panel revision changed; read get_panel and review the latest note before saving again')
        try:
            reply=self._panel_request('/api/app-write','update_panel_note',args)
        except RuntimeError as error:
            if 'HTTP 409' in str(error):
                raise ValueError('Panel revision changed during save; read get_panel and review before retrying') from None
            raise RuntimeError('Panel save was not confirmed. It may have saved; read get_panel before retrying. '+str(error)) from None
        saved=reply.get('result',{})
        version=args['expected_version']+(1 if saved.get('changed') is True else 0)
        if type(saved.get('changed')) is not bool or type(saved.get('version')) is not int or saved['version']!=version:
            raise RuntimeError('Panel save response was incomplete; read get_panel before retrying')
        try:
            fresh=self.panel('get_panel',{'mnid':args['mnid']})
            panel=fresh.get('result',{});entry=panel.get('entry') or {}
            if str(panel.get('mnid'))!=args['mnid'] or panel.get('version')!=version or any(entry.get(k)!=args[k] for k in ('plot_label','note','state','source')):
                raise RuntimeError('Saved revision is no longer the current matching record')
        except (RuntimeError,ValueError):
            raise RuntimeError('Panel save acknowledged at revision %s, but read-back verification failed or a newer edit exists. Read get_panel before any retry.'%version) from None
        return {**reply,'verified':True,'verified_at':fresh.get('checked_at')}


class LegacyCloudSources(Sources):
    """Archived adapter for explicit legacy tests only. Never selected by the app.

    PostgreSQL errors never select this adapter or fall back to cloud data.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.panel_backend = None
