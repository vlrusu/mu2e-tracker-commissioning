"""Build display-only checkbox selections from fresh measured HV."""
import datetime as dt
import math
from assistant_run_hv import timestamp


def selection_from_hv(readback, inventory, now=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    if len(inventory)!=18 or {r['host'] for r in inventory}!={'psu%d'%i for i in range(18)}:
        raise ValueError('Selecting the whole display requires exactly PSU0–17 loaded')
    if any(r.get('busy') for r in inventory):
        raise ValueError('An HV/LV action is active; wait before replacing the checkbox selection')
    if readback.get('transaction_read_only')!='on':
        raise ValueError('Read-only HV archive data is required')
    end=timestamp(readback.get('query_end_utc'))
    if not 0 <= (now-end).total_seconds() <= 10:
        raise ValueError('HV readbacks expired before the selection could be updated; ask again')
    threshold=readback.get('threshold_v')
    if type(threshold) not in (int,float) or not math.isfinite(threshold) or threshold<0:
        raise ValueError('Invalid measured-HV selection boundary')
    rows=readback.get('measurements',[])
    if len(rows)!=216 or {(r['psu'],r['channel']) for r in rows}!={(p,c) for p in range(18) for c in range(12)}:
        raise ValueError('HV readbacks must identify all 216 PSU/channel addresses uniquely')
    selected={r['host']:[] for r in inventory};on=[];unknown=[];excluded=[]
    by_host={r['host']:r for r in inventory}
    for row in rows:
        host='psu%d'%row['psu'];channel=row['channel'];value=row.get('latest_v')
        entry={k:row.get(k) for k in ('mnid','latest_v','latest_at')}
        entry.update(host=host,channel=channel)
        fresh=False
        if row.get('stream_count')==1 and type(value) in (int,float) and math.isfinite(value) and row.get('latest_at'):
            sample=timestamp(row['latest_at'])
            fresh=sample<end and 0 <= (now-sample).total_seconds() <= 10
        if not fresh:
            unknown.append(entry)
        elif value>=threshold:
            selected[host].append(channel);on.append(entry)
            if channel not in by_host[host]['allowed']:
                excluded.append(entry)
    for channels in selected.values():channels.sort()
    return dict(selection=selected,selected=on,selected_count=len(on),unchecked_count=216-len(on),
        unknown=unknown,unknown_count=len(unknown),selected_profile_exclusions=excluded,
        threshold_v=threshold,query_end_utc=end.isoformat(),checked_at=now.isoformat(),
        effect='GUI HV checkboxes only; no ramp, DAC write, LV/HV power action or JSON file change',
        unknown_handling='Unknown/stale channels are unchecked; this does not establish that their HV is off',
        exclusions_handling='Currently energized excluded channels may be checked for display accuracy; hardware proposal exclusion rules are unchanged')
