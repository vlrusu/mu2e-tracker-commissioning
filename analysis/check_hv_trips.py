#!/usr/bin/env python3
"""Quick cached read-only HV drop check: python3 check_hv_trips.py RUN [--full]."""
from pathlib import Path
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
import argparse,csv,gzip,json,subprocess,time,sys
from hv_trip_check.core import dt,iso,screen,subtract,merge_windows,drawdown
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent))
from tracker_mapping import TrackerMapping
from psu_ssh import configured_psu,ssh_command

def save(path,data):
 temp=path.with_suffix(path.suffix+'.partial');temp.write_text(json.dumps(data,indent=2));temp.replace(path)
def remote(config):
 program='CONFIG = '+repr(config)+'\n'+(ROOT/'hv_trip_check/remote_read.py').read_text()
 command=ssh_command(configured_psu('psu0'),options=['-T'],timeout=15,
                     remote=['sudo','-n','env','PGPASSFILE=/etc/mu2e-tracker-lvhv-tools/postgres.pgpass','python3','-'])
 for attempt in range(2):
  p=subprocess.run(command,input=program.encode(),capture_output=True,timeout=120)
  if not p.returncode:return json.loads(gzip.decompress(p.stdout))
  if p.returncode!=255 or attempt:raise RuntimeError(p.stderr.decode(errors='replace').strip())
  time.sleep(1)

def run_start(run):
 config=ROOT/f'run{run}/config_snapshot.json'
 if config.exists():
  times=[dt(r[2]) for r in json.loads(config.read_text()).get('transitions',[]) if r[0]==run and r[1]==5]
  if times:return min(times),str(config)
 # Read only the run transition, rather than downloading complete configuration tables.
 program="""from pathlib import Path
import json,sys
sys.path.insert(0,'/home/mu2eshift/ots_trk');import run_times,psycopg2
E=run_times.database_environment(Path('/home/mu2eshift/ots_trk/db_setup_ots.sh'))
p={k:E['OTSDAQ_RUNINFO_DATABASE'+s] for k,s in [('dbname',''),('host','_HOST'),('port','_PORT'),('user','_USER'),('password','_PWD')] if E.get('OTSDAQ_RUNINFO_DATABASE'+s)}
c=psycopg2.connect(**p,connect_timeout=10,options='-c default_transaction_read_only=on -c statement_timeout=15000 -c timezone=UTC');c.set_session(readonly=True)
with c,c.cursor() as q:
 q.execute('SELECT min(transition_time) FROM online.run_transition WHERE run_number=%s AND type_id=5',(RUN,));v=q.fetchone()[0]
 if v is None:raise ValueError('Run start not found')
 print(v.isoformat())
""".replace('RUN',str(run))
  # No credential values are returned.
 command=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=15','-J','mu2eshift@mu2egateway01.fnal.gov','mu2eshift@mu2e-calo-01.fnal.gov','python3 -']
 p=subprocess.run(command,input=program,text=True,capture_output=True,timeout=45)
 if p.returncode:raise RuntimeError(p.stderr.strip())
 return dt(p.stdout.strip()),'read-only online.run_transition, ots_trk'

def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('run',type=int);parser.add_argument('--drop-v',type=float,default=20);parser.add_argument('--full',action='store_true',help='Re-read all history instead of cached incremental updates');args=parser.parse_args()
 if args.run<=0 or args.drop_v<=0:parser.error('Run and drop threshold must be positive')
 started=time.monotonic();folder=ROOT/f'run{args.run}/hv_trip_check';folder.mkdir(parents=True,exist_ok=True);cache_path=folder/'cache.json';cache=json.loads(cache_path.read_text()) if cache_path.exists() and not args.full else {}
 if cache:start,source=dt(cache['start']),cache['run_start_source']
 else:start,source=run_start(args.run)
 assert not cache or cache['run']==args.run
 scan_start=max(start,(dt(cache['end'])-timedelta(minutes=2)).replace(second=0,microsecond=0)) if cache else start
 update=remote(dict(mode='minutes',start=iso(scan_start)));end=dt(update['end']);assert end>start and (not cache or end>=dt(cache['end']))
 old={(r[0],r[1]):r for r in cache.get('rows',[])}
 for r in update['rows']:old[r[0],r[1]]=r
 rows=list(old.values());channels={r[0]:r for r in update['channels']};windows=screen(rows,start,end,args.drop_v)
 raw_path=folder/'raw_windows.json.gz';raw=json.loads(gzip.decompress(raw_path.read_bytes())) if raw_path.exists() and cache else dict(coverage=[],samples={})
 # Re-read recent raw intervals too, so the overlap covers delayed samples.
 if cache:
  raw['coverage']=[dict(c,end=iso(min(dt(c['end']),scan_start))) for c in raw['coverage'] if dt(c['start'])<scan_start]
 missing=[]
 for w in windows:missing+=subtract(w,[c for c in raw['coverage'] if c['cid']==w['cid']])
 missing=merge_windows(missing)
 if missing:
  chunks=remote(dict(mode='raw',windows=missing))
  for w in chunks:
   cid=str(w['cid']);known={a:b for a,b in raw['samples'].get(cid,[])};known.update(w['samples']);raw['samples'][cid]=sorted(known.items());raw['coverage'].append({k:w[k] for k in ['cid','start','end']})
  raw['coverage']=merge_windows(raw['coverage'])
  temp=raw_path.with_suffix('.gz.partial');temp.write_bytes(gzip.compress(json.dumps(raw,separators=(',',':')).encode()));temp.replace(raw_path)
 reverse={(r['psu'],r['hv_channel']):r['mnid'] for r in TrackerMapping().panels}
 drops=[]
 for w in windows:
  samples=[(a,b) for a,b in raw['samples'].get(str(w['cid']),[]) if dt(w['start'])<=dt(a)<dt(w['end'])];drop=drawdown(samples,args.drop_v)
  if drop:
   _,name,psu,ch=channels[w['cid']];drops.append(dict(mnid=reverse.get((psu,ch)),psu=psu,channel=ch,**drop))
 groups={}
 for r in rows:groups.setdefault(r[0],[]).append(r)
 incomplete=[]
 for cid,(_,name,psu,ch) in channels.items():
  rs=sorted(groups.get(cid,[]),key=lambda r:r[1]);problems=[]
  if not rs:problems.append('no samples')
  else:
   if (dt(rs[0][5])-start).total_seconds()>120:problems.append('late initial coverage')
   if (end-dt(rs[-1][6])).total_seconds()>60:problems.append('stale latest sample')
   if any((dt(b[5])-dt(a[6])).total_seconds()>120 for a,b in zip(rs,rs[1:])):problems.append('telemetry gap >120s')
  if problems:incomplete.append(dict(mnid=reverse.get((psu,ch)),psu=psu,channel=ch,reasons=problems,last_sample_utc=rs[-1][6] if rs else None,last_minute_range_V=rs[-1][3:5] if rs else None))
 fresh_powered=[]
 for cid,(_,name,psu,ch) in channels.items():
  rs=sorted(groups.get(cid,[]),key=lambda r:r[1])
  if rs and rs[-1][3]>1000 and (end-dt(rs[-1][6])).total_seconds()<=60:fresh_powered.append(dict(mnid=reverse.get((psu,ch)),psu=psu,channel=ch,last_sample_utc=rs[-1][6],last_minute_range_V=rs[-1][3:5]))
 report=dict(fresh_powered_panels=fresh_powered,run=args.run,start=iso(start),end=iso(end),run_start_source=source,threshold_V=args.drop_v,archive_voltage_channels=len(channels),channels_with_samples=len(groups),drop_intervals=drops,incomplete_channels=incomplete,minute_candidate_windows=len(windows),queried_from=iso(scan_start),new_minute_rows=len(update['rows']),new_raw_windows=len(missing),elapsed_seconds=round(time.monotonic()-started,3),method='Minute min/max screening followed by ordered raw-sample peak-to-trough verification; >20V flags measured drops, not confirmed protection trips. Cached history plus last2minutes re-read; --full refreshes all history. Scope is run start through database snapshot, including any later time after run stop.')
 save(cache_path,dict(run=args.run,start=iso(start),end=iso(end),run_start_source=source,rows=rows));save(folder/'latest.json',report)
 z=ZoneInfo('America/Chicago');print(f"Run {args.run}: {start.astimezone(z):%Y-%m-%d %H:%M:%S}–{end.astimezone(z):%H:%M:%S %Z}")
 print(f"{len(drops)} voltage-drop interval(s) >{args.drop_v:g} V; {len(groups)}/{len(channels)} channels have samples.")
 for d in drops:print(f"  MN{d['mnid']} {d['psu']}/ch{d['channel']}: {d['before_V']:.1f}→{d['after_V']:.1f} V, trough {dt(d['trough_utc']).astimezone(z):%H:%M:%S %Z}")
 if len(channels)!=216:print(f"Coverage warning: expected216 archive voltage channels, found{len(channels)}.")
 if incomplete:print(f"Coverage warning: {len(incomplete)} channels missing/stale/gapped; see latest.json.")
 print(f"Checked in {report['elapsed_seconds']:.2f}s; fetched {len(update['rows'])} minute rows, {len(missing)} raw window(s).")
 print(f"Report: {folder/'latest.json'}")
if __name__=='__main__':
 try:main()
 except (RuntimeError,ValueError,subprocess.TimeoutExpired) as e:print(f'Check failed: {e}',file=sys.stderr);sys.exit(1)
