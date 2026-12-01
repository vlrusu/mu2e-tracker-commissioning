"""Panel Register PostgreSQL adapter. No PSU/OTS/hardware imports or commands.

The laptop sends fixed application code and JSON over authenticated SSH. Only
dl-01 reads the protected DB setup; database credentials never reach the laptop.
All writes append a revision in one transaction, including any new image bytes.
"""
import base64
import copy
import datetime as dt
import getpass
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import uuid

SOURCE = 'PostgreSQL run_info.panel_register on mu2e-dcs-01:5434 via dl-01'
MAX_IMAGE = 5 * 1024 * 1024
FIELDS = ('plot_label', 'note', 'state', 'source')


def mn_number(value):
    match = re.fullmatch(r'(?:MN)?([0-9]{1,3})', str(value).strip(), re.I)
    if not match or not 1 <= int(match[1]) <= 999:
        raise ValueError('Enter an MN number between 1 and 999')
    return str(int(match[1]))


def image_type(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'): return 'image/png'
    if data.startswith(b'\xff\xd8\xff'): return 'image/jpeg'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP': return 'image/webp'
    raise ValueError('Images must be PNG, JPEG or WebP')


def connection_parameters():
    code = "import json,os; print(json.dumps({k:v for k,v in os.environ.items() if k.startswith('OTSDAQ_RUNINFO_DATABASE')}))"
    result = subprocess.run(['bash', '-c', 'set +x; source "$1" >/dev/null 2>&1 || exit; exec "$2" -c "$3"',
                             'panel-register', '/home/mu2eshift/.secrets/db_setup_ots.sh', sys.executable, code],
                            capture_output=True, text=True, timeout=15)
    if result.returncode: raise RuntimeError('Database setup is unavailable on dl-01')
    env = json.loads(result.stdout)
    prefix = 'OTSDAQ_RUNINFO_DATABASE'
    params = {key: env[prefix + suffix] for key, suffix in
              (('dbname', ''), ('host', '_HOST'), ('port', '_PORT'), ('user', '_USER'), ('password', '_PWD'))
              if env.get(prefix + suffix)}
    if (params.get('dbname'), params.get('host'), str(params.get('port')), params.get('user')) != (
            'run_info', 'mu2e-dcs-01', '5434', 'run_user'):
        # Hosts may be configured with the official FQDN.
        if (params.get('dbname'), params.get('host'), str(params.get('port')), params.get('user')) != (
                'run_info', 'mu2e-dcs-01.fnal.gov', '5434', 'run_user'):
            raise RuntimeError('Database setup does not match the migrated register')
    return dict(params, connect_timeout=10, application_name='mu2e-panel-register-desktop')


def json_param(value):
    return json.dumps(value, ensure_ascii=False)


def get_record(cur, args):
    if args.get('mnid') is not None:
        mnid = mn_number(args['mnid'])
    else:
        psu = args.get('psu', '')
        match = re.fullmatch(r'(?:mu2e-trk-)?psu(\d{1,2})', psu)
        channel = args.get('hv_channel')
        if not match or type(channel) is not int or not 0 <= channel < 12:
            raise ValueError('Supply an MN number or PSU and zero-based HV channel')
        cur.execute("SELECT mnid FROM panel_register.locations WHERE snapshot->>'psu'=%s AND snapshot->>'hv_channel'=%s",
                    ('psu' + str(int(match[1])), str(channel)))
        rows = cur.fetchall()
        if len(rows) != 1: raise ValueError('Saved location is missing or ambiguous')
        mnid = rows[0][0]
    cur.execute('SELECT snapshot, provenance FROM panel_register.locations WHERE mnid=%s', (mnid,))
    location = cur.fetchone()
    cur.execute('SELECT version, entry, history FROM panel_register.records WHERE mnid=%s', (mnid,))
    row = cur.fetchone()
    if not location and not row: raise ValueError('Panel is absent from the imported register')
    return dict(mnid=mnid, version=row[0] if row else -1, entry=row[1] if row else None,
                history=row[2] if row else [], location=location[0] if location else None,
                mapping_provenance=location[1] if location else 'No saved location')


def search_records(cur, args):
    query = args.get('query', '')
    limit = args.get('limit', 216)
    if not isinstance(query, str) or len(query) > 1000 or type(limit) is not int or not 1 <= limit <= 216:
        raise ValueError('Invalid panel search')
    cur.execute('''SELECT coalesce(l.mnid,n.mnid), coalesce(n.revision,-1), n.entry, l.snapshot
        FROM panel_register.locations l FULL JOIN panel_register.current_notes n USING(mnid)
        ORDER BY coalesce(l.mnid,n.mnid)::integer''')
    terms = query.casefold().split()
    matches = []
    for mnid, version, entry, location in cur.fetchall():
        panel = dict(mnid=mnid, version=version, entry=entry, location=location)
        haystack = ('MN' + mnid + ' ' + json.dumps(panel, ensure_ascii=False)).casefold()
        if all(term in haystack for term in terms): matches.append(panel)
    return dict(panels=matches[:limit], total_matches=len(matches), truncated=len(matches) > limit)


def save_record(cur, args, actor):
    from psycopg2 import Binary
    allowed = {'mnid', 'expected_version', *FIELDS, 'attachments'}
    if not isinstance(args, dict) or set(args) - allowed or not (allowed - {'attachments'}) <= set(args):
        raise ValueError('Invalid panel edit fields')
    mnid = mn_number(args['mnid'])
    if type(args['expected_version']) is not int or args['expected_version'] < -1:
        raise ValueError('Load a panel revision before saving')
    for field, maximum in (('plot_label', 500), ('note', 50000), ('source', 5000)):
        value = args[field]
        if not isinstance(value, str) or len(value) > maximum or (field != 'plot_label' and not value.strip()):
            raise ValueError('Invalid or overlong ' + field)
    if args['state'] not in ('reported', 'confirmed', 'resolved', 'unknown'):
        raise ValueError('Invalid status')
    # All desktop writers take the same transaction lock, including first notes.
    cur.execute('SELECT pg_advisory_xact_lock(125479, %s)', (int(mnid),))
    before = get_record(cur, {'mnid': mnid})
    if before['version'] != args['expected_version']:
        raise ValueError('Panel revision changed. Reload and review before saving; your draft is retained.')
    cur.execute('SELECT import_id FROM panel_register.locations WHERE mnid=%s', (mnid,))
    lineage = cur.fetchone()
    if not lineage: raise ValueError('Panel has no imported location; no edit saved')
    entry = copy.deepcopy(before['entry'] or {})  # Preserve instructions and unknown metadata.
    entry.update({key: args[key] for key in FIELDS})
    entry['plot_label'] = entry['plot_label'].strip()
    entry['source'] = entry['source'].strip()
    attachments = args.get('attachments', entry.get('attachments', []))
    if not isinstance(attachments, list) or len(attachments) > 8:
        raise ValueError('At most eight images per note')
    images, seen = [], set()
    for attachment in attachments:
        if not isinstance(attachment, dict): raise ValueError('Invalid image')
        caption = attachment.get('caption', '')
        if not isinstance(caption, str) or len(caption) > 2000: raise ValueError('Invalid image caption')
        if 'data_base64' in attachment:
            try: data = base64.b64decode(attachment['data_base64'], validate=True)
            except Exception: raise ValueError('Invalid image bytes') from None
            if not 1 <= len(data) <= MAX_IMAGE: raise ValueError('Image exceeds 5 MiB')
            mime = image_type(data)
            image_id = uuid.uuid4().hex
            filename = Path(str(attachment.get('filename', 'image'))).name[:250]
            metadata = dict(id=image_id, filename=filename, content_type=mime, bytes=len(data))
            cur.execute('''INSERT INTO panel_register.images
                (id,mnid,content_type,filename,content,sha256,metadata,import_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s)''',
                (image_id, mnid, mime, filename, Binary(data), hashlib.sha256(data).hexdigest(),
                 json_param(metadata), lineage[0]))
        else:
            image_id = attachment.get('id')
            cur.execute('SELECT metadata FROM panel_register.images WHERE id=%s AND mnid=%s', (image_id, mnid))
            stored = cur.fetchone()
            if not stored: raise ValueError('Image is missing or belongs to another panel')
            # Retain imported metadata, and bind this reference to this panel's stored bytes.
            metadata = {k: v for k, v in attachment.items() if k != 'data_base64'}
            metadata.update(stored[0])
        if image_id in seen: raise ValueError('Duplicate image reference')
        seen.add(image_id)
        images.append(dict(metadata, caption=caption))
    if images or 'attachments' in entry: entry['attachments'] = images
    changed = entry != (before['entry'] or {})
    if changed:
        cur.execute('SELECT clock_timestamp()')
        now = cur.fetchone()[0].astimezone(dt.timezone.utc).isoformat()
        entry.update(author=actor, updated=now)
        cur.execute('''INSERT INTO panel_register.note_revisions
            (mnid,revision,snapshot,original_updated,recorded_at,import_id)
            VALUES (%s,%s,%s::jsonb,%s,%s,%s)''',
            (mnid, before['version'] + 1, json_param(entry), now, now, lineage[0]))
    panel = get_record(cur, {'mnid': mnid})
    return dict(changed=changed, version=panel['version'], panel=panel)


def handle(connection, request):
    name, args = request['name'], request.get('arguments', {})
    with connection.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='15s'")
        cur.execute("SET LOCAL lock_timeout='5s'")
        if name == 'get_panel': return get_record(cur, args)
        if name == 'search_panels': return search_records(cur, args)
        if name == 'update_panel_note':
            actor = request.get('actor', '')
            if not isinstance(actor, str) or not actor.strip() or len(actor) > 200:
                raise ValueError('Missing desktop operator attribution')
            return save_record(cur, args, actor)
        if name == 'get_image':
            mnid = mn_number(args['mnid'])
            cur.execute('SELECT content,sha256,content_type,filename FROM panel_register.images WHERE id=%s AND mnid=%s',
                        (args['id'], mnid))
            row = cur.fetchone()
            if not row: raise ValueError('Image is not available for this panel')
            data = bytes(row[0])
            if hashlib.sha256(data).hexdigest() != row[1]: raise ValueError('Image integrity check failed')
            return dict(data_base64=base64.b64encode(data).decode(), content_type=row[2], filename=row[3])
        raise ValueError('Unknown Panel Register operation')


def remote_main(encoded):
    try:
        import psycopg2
        request = json.loads(base64.b64decode(encoded))
        connection = psycopg2.connect(**connection_parameters())
        try:
            connection.set_session(readonly=request['name'] != 'update_panel_note')
            with connection: result = handle(connection, request)
        finally: connection.close()
        print(json.dumps(dict(result=result)))
    except ValueError as error:
        print(json.dumps(dict(error=str(error))))
    except Exception:
        # Never expose driver/shell exceptions or connection strings.
        print(json.dumps(dict(error='Panel database request failed. Check VPN/SSH/database access. If saving, reload before retrying; the commit may have succeeded.')))


class PanelDatabase:
    synthetic = False

    def __init__(self, runner=subprocess.run):
        self.runner = runner

    def request(self, name, arguments):
        if name not in ('get_panel', 'search_panels', 'update_panel_note', 'get_image'):
            raise ValueError('Unknown Panel Register operation')
        request = dict(name=name, arguments=arguments, actor=getpass.getuser() + ' (desktop via mu2eshift SSH)')
        encoded = base64.b64encode(json.dumps(request).encode()).decode()
        code = Path(__file__).read_text() + '\nremote_main(' + repr(encoded) + ')\n'
        command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                   '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
                   'mu2eshift@mu2e-dl-01', 'python3', '-']
        try:
            response = self.runner(command, input=code, text=True, capture_output=True, timeout=55)
            if response.returncode: raise RuntimeError('Panel database SSH failed. Check VPN/Kerberos/SSH access; drafts are retained. Reload before retrying an uncertain save.')
            result = json.loads(response.stdout)
        except (subprocess.TimeoutExpired, ValueError, OSError):
            raise RuntimeError('Panel database response unavailable. Draft retained. Reload before retrying an uncertain save.') from None
        if result.get('error'): raise RuntimeError(result['error'])
        return dict(result=result['result'], source=SOURCE, checked_at=dt.datetime.now(dt.timezone.utc).isoformat())

    def panel(self, name, args):
        return self.request(name, args)

    def update_panel_note(self, **args):
        # One write attempt only; independent read-back checks the committed result.
        response = self.request('update_panel_note', args)
        saved = response['result']
        try:
            fresh = self.panel('get_panel', dict(mnid=args['mnid']))
            if fresh['result'] != saved['panel']:
                raise RuntimeError('Current record differs')
        except (RuntimeError, ValueError, KeyError):
            raise RuntimeError('Save acknowledged, but read-back failed or a newer edit exists. Reload before any retry.') from None
        return dict(response, verified=True, verified_at=fresh['checked_at'])

    def get_image(self, mnid, image_id):
        result = self.request('get_image', dict(mnid=mnid, id=image_id))['result']
        return base64.b64decode(result['data_base64'])


class MemoryPanelDatabase:
    """Isolated tab/assistant fixture. Never connects to SSH or PostgreSQL."""
    synthetic = True

    def __init__(self):
        self.lock = threading.RLock()
        self.records = {f'SIM{i:03d}': dict(mnid=f'SIM{i:03d}', version=0, history=[],
            entry=dict(plot_label='Simulated issue', note='Synthetic observation; cause unknown.',
                       state='reported', source='SYNTHETIC fixture', author='Simulator', updated='2026-11-09'),
            location=None) for i in range(216)}
        self.images = {}

    def panel(self, name, args):
        with self.lock:
            if name == 'get_panel':
                if args.get('mnid') not in self.records: raise ValueError('Synthetic mode requires SIM000..SIM215')
                result = self.records[args['mnid']]
            elif name == 'search_panels':
                terms = args.get('query', '').casefold().split()
                rows = [row for row in self.records.values() if all(t in str(row).casefold() for t in terms)]
                limit = args.get('limit', 216)
                result = dict(panels=rows[:limit], total_matches=len(rows), truncated=len(rows)>limit)
            else: raise ValueError('Unknown synthetic read')
            return dict(result=copy.deepcopy(result), synthetic=True, source='SYNTHETIC in-memory panel register',
                        checked_at=dt.datetime.now(dt.timezone.utc).isoformat())

    def update_panel_note(self, **args):
        from panel_note_update import validate_note_update
        fields = {k: v for k, v in args.items() if k != 'attachments'}
        validate_note_update(fields, synthetic=True)
        with self.lock:
            before = self.panel('get_panel', dict(mnid=args['mnid']))['result']
            if before['version'] != args['expected_version']: raise ValueError('Panel revision changed; reload before saving')
            entry = copy.deepcopy(before['entry']); entry.update({k: args[k] for k in FIELDS})
            if 'attachments' in args:
                images = copy.deepcopy(args['attachments'])
                if len(images)>8: raise ValueError('At most eight images per note')
                for image in images:
                    if 'data_base64' in image:
                        data = base64.b64decode(image.pop('data_base64'))
                        if not 1<=len(data)<=MAX_IMAGE: raise ValueError('Invalid image size')
                        image.update(id=uuid.uuid4().hex, content_type=image_type(data), bytes=len(data))
                        self.images[(args['mnid'], image['id'])] = data
                if images or 'attachments' in entry: entry['attachments'] = images
            changed = entry != before['entry']
            if changed:
                now = dt.datetime.now(dt.timezone.utc).isoformat()
                updated = copy.deepcopy(before)
                updated['history'].append(dict(archived_at=now, reason='superseded', replaced_by='Simulator', entry=before['entry']))
                entry.update(author='Simulator', updated=now)
                updated.update(entry=entry, version=before['version']+1)
                self.records[args['mnid']] = updated
            return dict(verified=True, synthetic=True, result=dict(changed=changed,
                version=self.records[args['mnid']]['version'], panel=copy.deepcopy(self.records[args['mnid']])) )

    def get_image(self, mnid, image_id):
        return self.images[(mnid, image_id)]
