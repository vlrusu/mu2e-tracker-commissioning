#!/usr/bin/env python3
"""Check local dependencies; optionally compile occupancy. No network operations."""
import argparse,importlib.util,shlex,shutil,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--build',action='store_true');a=p.parse_args()
checks={'Python >=3.11':sys.version_info>=(3,11),'ROOT executable':bool(shutil.which('root')),'root-config':bool(shutil.which('root-config')),'C++ compiler':bool(shutil.which('c++')),'SSH':bool(shutil.which('ssh')),'SCP':bool(shutil.which('scp')),'PyROOT':importlib.util.find_spec('ROOT') is not None,'NumPy':importlib.util.find_spec('numpy') is not None,'repo skill':(ROOT.parent/'.agents/skills/mu2e-tracker-commissioning/SKILL.md').is_file()}
for k,v in checks.items():print(('OK   ' if v else 'MISS ')+k)
if not all(checks.values()):sys.exit(1)
if a.build:
 flags=shlex.split(subprocess.check_output(['root-config','--cflags','--libs'],text=True))
 subprocess.run(['c++','-std=c++17','-O2',str(ROOT/'sh_occupancy.cpp'),*flags,'-o',str(ROOT/'sh_occupancy')],check=True)
 print('Built sh_occupancy for this machine')
