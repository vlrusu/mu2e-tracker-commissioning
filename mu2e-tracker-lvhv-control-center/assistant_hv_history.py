"""Read-only panel voltage history, loss brackets, and full local sample export."""
import datetime as dt
import json
import math
from pathlib import Path
import re
import uuid

from assistant_run_hv import UTC, load_panel_mapping, timestamp


def history_request(mnids, start_utc, end_utc, threshold_v, now):
    if not isinstance(mnids,list) or not 1 <= len(mnids) <= 6:
        raise ValueError('Select between one and six MN panels per history query')
    names=[]
    for name in mnids:
        if not isinstance(name,str) or not re.fullmatch(r'MN\d{1,3}',name.upper()):
            raise ValueError('Use panel names such as MN179')
        names.append('MN%03d'%int(name[2:]))
    if len(set(names))!=len(names):
        raise ValueError('Select each panel only once')
    start,end=timestamp(start_utc),timestamp(end_utc)
    if not start < end <= now or end-start > dt.timedelta(days=7):
        raise ValueError('History requires a past interval of at most seven days with explicit timezones')
    threshold=1000.0 if threshold_v is None else threshold_v
    if type(threshold) not in (int,float) or not math.isfinite(threshold) or threshold<0:
        raise ValueError('Voltage threshold must be a finite, nonnegative number')
    return names,start,end,float(threshold)


def summarize_history(row, start, end, threshold):
    """Find every observed threshold crossing; retain uncertainty across gaps."""
    samples=row['samples']
    transitions=[]
    previous_at=None
    known=None
    unknown_since=0
    bracket_gap=0.0
    unknown_count=0
    max_gap=0.0
    for sample in samples:
        at=timestamp(sample['at'])
        if not start <= at <= end or (previous_at is not None and at<=previous_at):
            raise ValueError('History samples must be unique, ordered and inside the requested interval')
        if previous_at is not None:
            gap=(at-previous_at).total_seconds()
            max_gap=max(max_gap,gap)
            bracket_gap=max(bracket_gap,gap)
        previous_at=at
        voltage=sample['voltage_v']
        if type(voltage) not in (int,float) or not math.isfinite(voltage):
            unknown_count+=1
            unknown_since+=1
            continue
        state=voltage>=threshold
        if known is not None and known[1]!=state:
            transitions.append(dict(
                kind='hv_loss' if known[1] else 'hv_recovery',
                last_before=known[0],first_after=sample,
                interval_seconds=(at-timestamp(known[0]['at'])).total_seconds(),
                intervening_unknown_samples=unknown_since,
                max_sample_gap_seconds=bracket_gap,
                gap_over_10_seconds=bracket_gap>10))
        known=(sample,state)
        unknown_since=0
        bracket_gap=0.0
    if row['stream_count']!=1 and samples:
        raise ValueError('Ambiguous archive streams cannot supply history samples')
    return dict(sample_count=len(samples),unknown_samples=unknown_count,
        stream_count=row['stream_count'],
        status='available' if len(samples)>unknown_count and row['stream_count']==1 else 'unknown',
        first_sample=samples[0] if samples else None,last_sample=samples[-1] if samples else None,
        start_distance_seconds=(timestamp(samples[0]['at'])-start).total_seconds() if samples else None,
        end_distance_seconds=(end-timestamp(samples[-1]['at'])).total_seconds() if samples else None,
        max_sample_gap_seconds=max_gap,
        hv_loss_count=sum(t['kind']=='hv_loss' for t in transitions),
        hv_recovery_count=sum(t['kind']=='hv_recovery' for t in transitions),
        transitions=transitions[:200],transitions_truncated=len(transitions)>200)


def query_hv_history(sources,mnids,start_utc,end_utc,threshold_v,
                     now=lambda:dt.datetime.now(UTC)):
    names,start,end,threshold=history_request(mnids,start_utc,end_utc,threshold_v,now())
    mapping,provenance=load_panel_mapping(Path(__file__).resolve().parents[1]/'analysis')
    inverse={v['mnid']:key for key,v in mapping.items()}
    if any(name not in inverse for name in names):
        raise ValueError('Requested panel is absent from the established mapping snapshot')
    targets=[inverse[name] for name in names]
    data=sources.archive_voltage_history(start.isoformat(),end.isoformat(),targets)
    if data.get('transaction_read_only')!='on':
        raise ValueError('Archive read-only transaction was not verified')
    rows=data['rows']
    if len(rows)!=len(targets) or {(r['psu'],r['channel']) for r in rows}!=set(targets):
        raise ValueError('History result must include exactly the requested channels')
    panels=[]
    full=[]
    for row in rows:
        record=mapping[(row['psu'],row['channel'])]
        panels.append(dict(psu=row['psu'],channel=row['channel'],**record,
                           **summarize_history(row,start,end,threshold)))
        full.append(dict(**row,**record))
    result=dict(query_start_utc=start.isoformat(),query_end_utc=end.isoformat(),
        interval='[start, end], both endpoints inclusive; no run association implied',
        checked_at=now().isoformat(),threshold_v=threshold,transaction_read_only='on',
        archive_source='mu2e-dcs-01.fnal.gov:5434/dcs_archive public.trk_channel/public.trk_value, quantity=vhv_v, unit=V',
        mapping_provenance=provenance,panels=panels,
        interpretation='All archived voltage timestamps in the interval were examined, without downsampling. '
        'HV loss means measured voltage crossed from >= threshold_v to below threshold_v. '
        'It brackets a voltage loss, not a confirmed trip, exact event time, or proof of continuous HV between samples. '
        'No crossing or missing data does not prove there was no trip. Null/conflicting readings are unknown. '
        'Identical duplicate timestamps are coalesced; the export contains every timestamp, not separate duplicate rows. '
        'Gaps over 10 seconds are flagged as an analysis convention, not a hardware limit. '
        'At most 200 transitions per panel are returned to chat; the full sample export retains every timestamp.')
    # Fixed app-owned destination and unique filename; model cannot choose a path.
    folder=Path(__file__).resolve().parent/'audit'/'hv-history'
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/('hv-history-'+now().strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex+'.json')
    created=False
    try:
        with path.open('x') as output:
            created=True
            json.dump(dict(**result,readings=full),output,allow_nan=False)
    except Exception:
        if created:
            path.unlink(missing_ok=True)
        raise
    result['full_readings_file']=str(path)
    return result
