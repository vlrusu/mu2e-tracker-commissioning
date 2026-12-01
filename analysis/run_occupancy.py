#!/usr/bin/env python3
"""Occupancy-only closed-file snapshot; no hardware or configuration writes."""
import argparse,datetime,hashlib,json,re,shlex,shutil,subprocess,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent

def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('run',type=int);p.add_argument('--host',default='mu2e-dl-01');p.add_argument('--scratch',default='/scratch/mu2e/vrusu')
 p.add_argument('--daq-dir',default='/home/mu2etrk/daquser_002');p.add_argument('--environment',default='v001');p.add_argument('--input-dir',default='/data/mu2e/DAQ/debug')
 p.add_argument('--jobs',type=int,default=3);p.add_argument('--max-files',type=int);p.add_argument('--resume',type=Path);p.add_argument('--output-dir',type=Path)
 p.add_argument('--keep-shards',action='store_true',help='Preserve redundant remote part ROOTs after verified download')
 a=p.parse_args()
 if a.run<=0 or not 1<=a.jobs<=8 or (a.max_files is not None and a.max_files<=0):p.error('Invalid run/jobs/max-files')
 if not re.fullmatch(r'/scratch/[A-Za-z0-9_/.-]+',a.scratch) or '..' in Path(a.scratch).parts:p.error('scratch must be an absolute /scratch path without traversal')
 for cmd in ['ssh','scp','root']:
  if not shutil.which(cmd):p.error(f'{cmd} missing from PATH')
 if not (ROOT/'sh_occupancy').is_file():p.error('Run python3 setup.py --build first')
 if a.resume:
  out=a.resume.resolve();cfg=json.loads((out/'job.json').read_text());assert cfg['run']==a.run
 else:
  out=(a.output_dir or ROOT/f'run{a.run}'/('occupancy_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))).resolve();out.mkdir(parents=True,exist_ok=False)
  cfg={k:v for k,v in vars(a).items() if k not in ['resume','output_dir']}
  cmd=f'mkdir -p {shlex.quote(a.scratch)} && mktemp -d {shlex.quote(a.scratch+"/occupancy_"+str(a.run)+".XXXXXX")}'
  remote=subprocess.check_output(['ssh',a.host,cmd],text=True).strip()
  if not re.fullmatch(re.escape(a.scratch.rstrip('/'))+r'/occupancy_\d+\.[A-Za-z0-9]+',remote):raise RuntimeError('Unexpected remote directory')
  cfg['remote']=remote;(out/'job.json').write_text(json.dumps(cfg,indent=2))
  stage=out/'reconstruction';stage.mkdir()
  for src in (ROOT/'occupancy_job').iterdir():
   if src.is_file(): (stage/src.name).write_text(src.read_text().replace('125686',str(a.run)))
  shutil.copy2(out/'job.json',stage/'job.json')
  launch=f'''#!/bin/bash
set -e
job_dir={shlex.quote(remote)}
trap 'echo $? > "$job_dir/driver.exit"' EXIT
cd {shlex.quote(a.daq_dir)}
source setup_daq.sh {shlex.quote(a.environment)}
cd "$job_dir"
python3 -u run.py > driver.log 2>&1
'''
  (stage/'launch.sh').write_text(launch)
  subprocess.run(['scp',*[str(x) for x in stage.iterdir() if x.is_file()],f'{a.host}:{remote}/'],check=True)
  subprocess.run(['ssh',a.host,f'cd {shlex.quote(remote)} && nohup bash launch.sh </dev/null > launch.log 2>&1 &'],check=True)
 host=cfg['host'];remote=cfg['remote'];q=shlex.quote(remote)
 print(f'Resume: python3 run_occupancy.py {a.run} --resume {shlex.quote(str(out))}',flush=True)
 while True:
  r=subprocess.run(['ssh',host,f'cat {q}/driver.exit'],capture_output=True,text=True)
  if r.returncode==0:
   if r.stdout.strip()!='0':raise RuntimeError(f'Job failed; inspect {host}:{remote}/driver.log and launch.log')
   break
  time.sleep(10)
 subprocess.run(['ssh',host,f'cd {q} && test -f DONE && sha256sum run{a.run}_ntuple.root > checksums.sha256 && tar czf provenance.tgz *.py *.C *.fcl *.txt *.csv *.h *.json *.log *.exit *.sh DONE checksums.sha256'],check=True)
 stage=out/'reconstruction';stage.mkdir(exist_ok=True)
 names=[f'run{a.run}_ntuple.root','checksums.sha256','provenance.tgz','counts.json','source_inventory.json','hist.log','ranges.json']
 subprocess.run(['scp',*[f'{host}:{remote}/{n}' for n in names],str(stage)],check=True)
 for line in (stage/'checksums.sha256').read_text().splitlines():
  expected,name=line.split();assert Path(name).name==name
  with (stage/name).open('rb') as f:
   digest=hashlib.file_digest(f,'sha256').hexdigest()
  if digest!=expected:raise RuntimeError('Download checksum mismatch')
 plots=out/'occupancy';plots.mkdir(exist_ok=True)
 for src in (ROOT/'occupancy_job').iterdir():
  if src.name in ['plot_summary.C','plot_linear_map_red_cap500.py','diagnostics.py','label_mn_map.py']:(plots/src.name).write_text(src.read_text().replace('125686',str(a.run)))
 for src in ROOT.glob('*_from_excel.csv'):shutil.copy2(src,plots/src.name)
 commands=[[str(ROOT/'sh_occupancy'),str(stage/f'run{a.run}_ntuple.root'),'0.0005','log'],['root','-l','-b','-q','plot_summary.C'],['python3','diagnostics.py'],['python3','plot_linear_map_red_cap500.py'],['python3','label_mn_map.py']]
 for i,cmd in enumerate(commands):
  with (plots/f'plot{i}.log').open('w') as log:r=subprocess.run(cmd,cwd=plots,stdout=log,stderr=subprocess.STDOUT)
  if r.returncode and not (i==0 and 'No sh hits found above edep threshold' in (plots/f'plot{i}.log').read_text()):raise RuntimeError(f'Plot failed: {cmd}')
 if not cfg.get('keep_shards'):
  # Only files listed by this job's own chunk count; preserve merged ntuple and provenance.
  ranges=json.loads((stage/'ranges.json').read_text());names=' '.join(shlex.quote(f'part{i}.root') for i in range(len(ranges)))
  subprocess.run(['ssh',host,f'cd {q} && test -f DONE && rm -- {names}'],check=True)
 (out/'COMPLETE.json').write_text(json.dumps(dict(run=a.run,files=len(json.loads((stage/'counts.json').read_text())),events=sum(json.loads((stage/'counts.json').read_text()).values()),edep_MeV=.0005,remote=remote),indent=2))
 print(f'Done: {plots}',flush=True)
if __name__=='__main__':main()
