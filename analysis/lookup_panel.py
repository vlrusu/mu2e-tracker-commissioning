#!/usr/bin/env python3
"""Read complete cached HV map, not live hardware state."""
from pathlib import Path
import argparse,json,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tracker_mapping import TrackerMapping
ROOT=Path(__file__).resolve().parent
def lookup(mnid=None,psu=None,channel=None):
 rows=TrackerMapping().panels
 return [dict(mnid=r['mnid'],psu=r['psu'],channel=r['hv_channel']) for r in rows if (mnid is None or r['mnid']==mnid) and (psu is None or r['psu']==f'mu2e-trk-psu{psu}') and (channel is None or r['hv_channel']==channel)]

def main():
 p=argparse.ArgumentParser(description=__doc__);g=p.add_mutually_exclusive_group(required=True);g.add_argument('--mnid',type=int);g.add_argument('--psu',type=int);p.add_argument('--channel',type=int);a=p.parse_args()
 if a.channel is not None and a.psu is None:p.error('--channel requires --psu')
 rows=lookup(a.mnid,a.psu,a.channel)
 if not rows:p.error('No mapping found')
 print(json.dumps(rows,indent=2));print('Source: station_mapping.json (packaged snapshot, not live state)')
if __name__=='__main__':main()
