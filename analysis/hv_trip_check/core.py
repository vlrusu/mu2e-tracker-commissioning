"""Conservative minute screening followed by time-ordered raw-voltage verification."""
from datetime import datetime,timedelta,timezone

def dt(s):return datetime.fromisoformat(s)
def iso(t):return t.astimezone(timezone.utc).isoformat()
def merge_windows(windows):
 out=[]
 for w in sorted(windows,key=lambda v:(v['cid'],v['start'])):
  if out and out[-1]['cid']==w['cid'] and dt(w['start'])<=dt(out[-1]['end']):out[-1]['end']=max(out[-1]['end'],w['end'])
  else:out.append(dict(w))
 return out

def screen(rows,start,end,threshold):
 groups={}
 for r in rows:groups.setdefault(r[0],[]).append(r)
 windows=[]
 for cid,rs in groups.items():
  rs.sort(key=lambda r:r[1]);peak=None;peak_time=None
  for r in rs:
   minute=dt(r[1]);low,high=float(r[3]),float(r[4]);down=peak is not None and peak-low>threshold
   if high-low>threshold or down:
    a=max(start,min(minute-timedelta(minutes=1),peak_time or minute));b=min(end,minute+timedelta(minutes=2))
    windows.append(dict(cid=cid,start=iso(a),end=iso(b)))
   if peak is None or high>=peak or down:peak=high;peak_time=minute
 return merge_windows(windows)

def subtract(window,covered):
 parts=[(dt(window['start']),dt(window['end']))]
 for c in covered:
  a,b=dt(c['start']),dt(c['end']);new=[]
  for lo,hi in parts:
   if a>=hi or b<=lo:new.append((lo,hi));continue
   if lo<a:new.append((lo,a))
   if b<hi:new.append((b,hi))
  parts=new
 return [dict(cid=window['cid'],start=iso(a),end=iso(b)) for a,b in parts if a<b]

def drawdown(samples,threshold):
 """Return the largest observed fall, keeping peak before trough; rises are not drops."""
 peak=None;peak_time=None;best=None
 for stamp,value in sorted(samples):
  if value is None:continue
  value=float(value)
  if peak is None or value>peak:peak=value;peak_time=stamp
  drop=peak-value
  if drop>threshold and (best is None or drop>best['drop_V']):best=dict(peak_utc=peak_time,trough_utc=stamp,before_V=peak,after_V=value,drop_V=drop)
 return best
