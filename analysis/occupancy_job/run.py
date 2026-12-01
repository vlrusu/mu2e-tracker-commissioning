from pathlib import Path
import os,time,json,shutil,subprocess,concurrent.futures,re
from driver_helpers import make_labels
job=Path.cwd();cfg=json.loads(Path("job.json").read_text());run=cfg["run"]
assert str(job).startswith(cfg['scratch'].rstrip('/')+'/')
assert shutil.disk_usage(job).free>20*1024**3
files=sorted(Path(cfg['input_dir']).glob(f'*.{run}_*.art'))
def snap(p):
 s=p.stat();return dict(path=str(p),size=s.st_size,mtime_ns=s.st_mtime_ns)
first={str(p):snap(p) for p in files};time.sleep(10);inv=[]
for p in files:
 a=snap(p)
 if a!=first[str(p)] or not a['size'] or time.time()-p.stat().st_mtime<60:continue
 r=subprocess.run(['lsof','-w','-n','-F','fa','--',str(p)],capture_output=True,text=True);assert r.returncode in (0,1) and not r.stderr.strip(),r.stderr
 if not any(line in ('aw','au') for line in r.stdout.splitlines()):inv.append(a)
assert inv
if cfg.get("max_files"):inv=inv[:cfg["max_files"]]
Path('source_inventory.json').write_text(json.dumps(inv,indent=2));Path('sources.txt').write_text(''.join(a['path']+'\n' for a in inv))
source=Path(cfg['daq_dir'])/cfg['environment']
for name in ['TrkPreampStraw_v2.txt','TrkDelayRStraw.txt','TrkDelayPanel.txt']:shutil.copy2(source/'daqana/calibrations'/name,name)
shutil.copy2(source/'Offline/TrackerConditions/data/TrkPanelMap.txt','TrkPanelMap.txt');shutil.copy2(source/'daqana/fcl/calibration_set_v0.fcl','calibration_set_v0.fcl');make_labels(run)
# Pin daqana libraries for this reconstruction, insulating it from shared reinstalls.
import hashlib
libdir=source/'.spack-env/view/lib'
libs=[f for f in libdir.iterdir() if (f.name.startswith('libdaqana_') or f.name.startswith('libmod_')) and f.is_file()]
manifest={}
for f in libs:
 before=hashlib.sha256(f.read_bytes()).hexdigest();shutil.copy2(f,job/f.name)
 assert hashlib.sha256((job/f.name).read_bytes()).hexdigest()==before
 assert hashlib.sha256(f.read_bytes()).hexdigest()==before
 manifest[f.name]=before
Path('library_checksums.json').write_text(json.dumps(manifest,indent=2))
env=os.environ.copy()
for k in ['CET_PLUGIN_PATH','LD_LIBRARY_PATH','FHICL_FILE_PATH','MU2E_SEARCH_PATH']:env[k]=str(job)+':'+env.get(k,'')
r=subprocess.run(['root','-l','-b','-q','count_inputs.C'],env=env,capture_output=True,text=True,check=True);Path('counts.log').write_text(r.stdout+r.stderr)
counts={a:int(n) for a,n in re.findall(r'INPUT_EVENTS (\S+) (\d+)',r.stdout)};assert len(counts)==len(inv)
Path('counts.json').write_text(json.dumps(counts,indent=2));print('Counts',counts,flush=True)
ranges=[(a,skip,min(5000,counts[a['path']]-skip)) for a in inv for skip in range(0,counts[a['path']],5000)];assert ranges
Path('ranges.json').write_text(json.dumps(ranges,indent=2))
def worker(i):
 a,skip,count=ranges[i];name=f'part{i}'
 Path(name+'.fcl').write_text(Path('base.fcl').read_text()+f'\nsource.skipEvents: {skip}\nsource.maxEvents: {count}\nservices.TFileService.fileName: "{name}.root"\n')
 with open(name+'.log','w') as log:r=subprocess.run(['mu2e','-c',name+'.fcl','-s',a['path']],env=env,stdout=log,stderr=subprocess.STDOUT)
 Path(name+'.exit').write_text(str(r.returncode));assert r.returncode==0
 print('Complete',name,count,flush=True)
with concurrent.futures.ThreadPoolExecutor(max_workers=cfg["jobs"]) as pool:list(pool.map(worker,range(len(ranges))))
for a in inv:assert snap(Path(a['path']))==a
with open('merge.log','w') as log:subprocess.run(['hadd','-f',f'run{run}_ntuple.root']+[f'part{i}.root' for i in range(len(ranges))],env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
Path('ntuples.txt').write_text(str(job/f'run{run}_ntuple.root')+'\n');n=sum(counts.values())
with open('hist.log','w') as log:subprocess.run(['root','-l','-b','-q',f'validate.C({n})'],env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
assert f'VALIDATED {n} events' in Path('hist.log').read_text()
Path('DONE').write_text(str(n));print('DONE',n,flush=True)
