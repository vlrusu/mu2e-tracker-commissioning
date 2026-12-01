"""Timestamp-bounded PostgreSQL HV readbacks. No hardware or database writes."""
import csv
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import re

UTC = dt.timezone.utc

# Uses the established psu7 archive-access path and its protected libpq file.
# Model arguments can supply only validated ISO timestamps through Python stdin.
ARCHIVE_READER = r'''
import os,json,datetime,math,psycopg2
os.environ.update(PGHOST='mu2e-dcs-01.fnal.gov',PGPORT='5434',
                  PGDATABASE='dcs_archive',PGUSER='dcs_writer',
                  PGPASSFILE='/etc/mu2e-tracker-lvhv-tools/postgres.pgpass')
try:
 c=psycopg2.connect(connect_timeout=7,options='-c default_transaction_read_only=on -c statement_timeout=30000 -c timezone=UTC')
 c.set_session(readonly=True)
 try:
  with c:
   with c.cursor() as q:
    q.execute('SHOW transaction_read_only')
    if q.fetchone()[0]!='on': raise ValueError('Read-only transaction required')
    q.execute("SELECT id,psu,channel FROM public.trk_channel WHERE quantity='vhv_v' AND unit='V'")
    metadata={}
    for cid,psu,channel in q.fetchall():
     metadata.setdefault((psu,channel),[]).append(cid)
    rows=[]
    history=args.get('mode')=='history'
    targets=args['channels'] if history else [(p,c) for p in range(18) for c in range(12)]
    remaining=200000
    for psu,channel in targets:
      ids=metadata.get(('mu2e-trk-psu'+str(psu),channel),[])
      if history:
       item=dict(psu=psu,channel=channel,stream_count=len(ids),samples=[])
       if len(ids)==1:
        # Read every timestamp in the requested interval, without downsampling.
        # Conflicting duplicates/nulls are unknown, never evidence of zero HV.
        q.execute("""SELECT time,CASE WHEN count(*)=count(value) AND min(value)=max(value)
          THEN min(value) ELSE NULL END
          FROM public.trk_value WHERE channel_id=%s
           AND time>=%s::timestamptz AND time<=%s::timestamptz
          GROUP BY time ORDER BY time ASC LIMIT %s""",
          (ids[0],args['start'],args['end'],remaining+1))
        for stamp,value in q.fetchall():
         if remaining==0:
          raise ValueError('history_sample_limit')
         remaining-=1
         value=float(value) if value is not None else None
         item['samples'].append(dict(at=stamp.isoformat(),voltage_v=value if value is not None and math.isfinite(value) else None))
       rows.append(item)
       continue
      item=dict(psu=psu,channel=channel,stream_count=len(ids),first_v=None,first_at=None,latest_v=None,latest_at=None)
      if len(ids)==1:
       for point,order in (('first','ASC'),('latest','DESC')):
        # Explicit time predicates allow archive chunk pruning. GROUP BY the
        # boundary timestamp makes conflicting duplicate samples unknown.
        sql="""SELECT time,CASE WHEN count(*)=count(value) AND min(value)=max(value)
          THEN min(value) ELSE NULL END
          FROM public.trk_value WHERE channel_id=%s
           AND time>=%s::timestamptz AND time<%s::timestamptz
          GROUP BY time ORDER BY time """+order+" LIMIT 1"
        q.execute(sql,(ids[0],args['start'],args['end']))
        sample=q.fetchone()
        if sample:
         stamp,value=sample
         item[point+'_v']=float(value) if value is not None else None
         item[point+'_at']=stamp.isoformat()
      rows.append(item)
    print(json.dumps(dict(transaction_read_only='on',rows=rows),allow_nan=False))
 finally: c.close()
except Exception as error:
 # Never print a driver exception, DSN, service credential or environment.
 message='Read-only HV archive query failed; check archive access/credentials or query timeout'
 if isinstance(error,ValueError) and error.args==('history_sample_limit',):
  message='History exceeds 200000 samples; retry fewer panels or shorter intervals. No partial result returned.'
 print(json.dumps({'error':message}))
'''


def timestamp(value):
    if not isinstance(value,str):
        raise ValueError('Expected a timestamp with an explicit timezone')
    result=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    if result.tzinfo is None:
        raise ValueError('Timestamp timezone is missing')
    return result.astimezone(UTC)


def active_run(context):
    state=context.get('state',{})
    if state.get('current_state') not in ('Running','Paused') or str(state.get('in_transition'))!='0':
        raise ValueError('Current run is not verified Running/Paused and outside a transition; specify a completed run number')
    match=re.fullmatch(r'(?:Current .+ Number:\s*)?(\d+)',str(state.get('run_number','')).strip())
    if not match or int(match[1]) <= 0:
        raise ValueError('Could not identify the current OTS run number unambiguously')
    return int(match[1])


def load_panel_mapping(analysis_dir, workbook_json=None):
    """Resolve the full channel grid from the shared authoritative snapshot."""
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from tracker_mapping import TrackerMapping
    snapshot=TrackerMapping(workbook_json or analysis_dir.parent/'station_mapping.json')
    mapping={(int(r['psu'].rsplit('psu',1)[1]),r['hv_channel']):
             dict(mnid=r['panel'],host=r['host'],slot=r['slot'],production_station=r['station'])
             for r in snapshot.panels}
    provenance=snapshot.provenance()
    return mapping,dict(description=provenance['description'],sources=[provenance])


def summarize(rows,mapping,start,end,threshold_v,max_age_s=10):
    expected={(p,c) for p in range(18) for c in range(12)}
    if len(rows)!=216 or {(r['psu'],r['channel']) for r in rows} != expected:
        raise ValueError('Archive result must include each of the 216 channels exactly once')
    if set(mapping)!=expected:
        raise ValueError('Panel mapping does not cover exactly the archive channel grid')
    counts={point:dict(on=0,below_threshold=0,unknown=0,above_20v=0) for point in ('first','latest')}
    output=[]
    for row in rows:
        item={**row,**mapping[(row['psu'],row['channel'])]}
        for point in ('first','latest'):
            state='unknown'
            value=row[point+'_v']; stamp=row[point+'_at']
            if row['stream_count']==1 and type(value) in (int,float) and math.isfinite(value) and stamp:
                sample=timestamp(stamp)
                lag=(sample-start).total_seconds() if point=='first' else (end-sample).total_seconds()
                item[point+'_boundary_distance_s']=lag
                if start <= sample < end and 0 <= lag <= max_age_s:
                    state='on' if value>=threshold_v else 'below_threshold'
                    if value>20:
                        counts[point]['above_20v']+=1
            counts[point][state]+=1
            item[point+'_state']=state
        output.append(item)
    return dict(counts=counts,measurements=output,threshold_v=threshold_v,
                threshold_definition='Measured voltage >= threshold_v; analysis boundary, not a hardware interlock or universal operating threshold',
                secondary_definition='above_20v counts measured voltage >20 V among boundary-fresh samples',
                max_boundary_distance_seconds=max_age_s,
                freshness_definition='First sample must be within 10 seconds after Start; latest sample within 10 seconds before query end. Otherwise unknown, not off.',
                interpretation='First/latest per-channel samples within the run interval, not a simultaneous snapshot or a count of panels ever on throughout the run')


def query_run_hv(sources,run,instance,threshold_v,now=lambda:dt.datetime.now(UTC)):
    if instance not in ('ots_trk','ots_ops') or (run is not None and (type(run) is not int or not 0 < run <= 2147483647)):
        raise ValueError('Select a valid OTS instance and positive integer run number, or null for current')
    threshold=1000.0 if threshold_v is None else threshold_v
    if type(threshold) not in (int,float) or not math.isfinite(threshold) or threshold<0:
        raise ValueError('Voltage threshold must be a finite, nonnegative number')
    context=None
    if run is None:
        context=sources.read_ots(instance,'tracker','')
        run=active_run(context)
    times=sources.run_times(run)
    if times.get('run') != run:
        raise ValueError('Run-log result does not match the requested run')
    start=timestamp(times.get('start'))
    as_of=now()
    stop=timestamp(times['stop']) if times.get('stop') else None
    if stop is None:
        if context is None:
            context=sources.read_ots(instance,'tracker','')
        if active_run(context)!=run:
            raise ValueError('No Stop recorded and this run is not verified active; cannot infer its end time')
    end=stop if stop is not None else as_of
    if not start < end <= as_of:
        raise ValueError('Run-log interval is empty, reversed or in the future')
    data=sources.archive_voltages(start.isoformat(),end.isoformat())
    if stop is None:
        # A run can stop while the query is in flight. Rebound the query instead
        # of counting post-Stop samples as belonging to this run.
        fresh=sources.run_times(run)
        if fresh.get('run')!=run or timestamp(fresh.get('start'))!=start:
            raise ValueError('Run-log identity/start changed during the query; retry')
        if fresh.get('stop'):
            stop=timestamp(fresh['stop'])
            if not start < stop <= now():
                raise ValueError('Run-log Stop is inconsistent with Start')
            if stop != end:
                end=stop
                data=sources.archive_voltages(start.isoformat(),end.isoformat())
    if data.get('transaction_read_only')!='on':
        raise ValueError('Archive read-only transaction was not verified')
    mapping,provenance=load_panel_mapping(Path(__file__).resolve().parents[1]/'analysis')
    result=summarize(data['rows'],mapping,start,end,float(threshold))
    result.update(run=run,start_utc=start.isoformat(),stop_utc=stop.isoformat() if stop else None,
        query_end_utc=end.isoformat(),interval='[Start, Stop) or [Start, as_of) for a verified active run; includes pauses',
        checked_at=now().isoformat(),transaction_read_only='on',
        run_times_source='mu2e-dl-01:/home/mu2eshift/ots_trk/run_times.py; PostgreSQL run/run_transition, first Start type5 / first Stop type1',
        archive_source='mu2e-dcs-01.fnal.gov:5434/dcs_archive public.trk_channel/public.trk_value, quantity=vhv_v, unit=V',
        run_identity_source={k:context.get(k) for k in ('instance','subsystem','checked_at','gateway','state')} if context else None,
        mapping_provenance=provenance)
    return result


def query_current_hv(sources,threshold_v,now=lambda:dt.datetime.now(UTC)):
    """Current archive readbacks, independent of whether any run is active."""
    threshold=1000.0 if threshold_v is None else threshold_v
    if type(threshold) not in (int,float) or not math.isfinite(threshold) or threshold<0:
        raise ValueError('Voltage threshold must be a finite, nonnegative number')
    end=now();start=end-dt.timedelta(seconds=30)
    data=sources.archive_voltages(start.isoformat(),end.isoformat())
    if data.get('transaction_read_only')!='on':
        raise ValueError('Archive read-only transaction was not verified')
    mapping,provenance=load_panel_mapping(Path(__file__).resolve().parents[1]/'analysis')
    result=summarize(data['rows'],mapping,start,end,float(threshold))
    result.update(query_start_utc=start.isoformat(),query_end_utc=end.isoformat(),checked_at=now().isoformat(),
        transaction_read_only='on',mapping_provenance=provenance,
        archive_source='mu2e-dcs-01.fnal.gov:5434/dcs_archive public.trk_channel/public.trk_value, quantity=vhv_v, unit=V',
        interpretation='Latest measured HV in a 30-second lookback; samples more than 10 seconds before the query end are unknown. No run association.')
    return result
