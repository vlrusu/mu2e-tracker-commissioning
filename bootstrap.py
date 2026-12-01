#!/usr/bin/env python3
"""Set up Mu2e sources and its pinned LVHVBox dependency; launch locally."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import urlsplit
from lvhv_dependency import validate_lock, ensure_sources, source_errors as lvhv_source_errors
from tracker_mapping import TrackerMapping, load_connections, sync_csvs

if sys.version_info < (3, 11):
    raise SystemExit('Python 3.11 or newer is required.')
import tomllib

ROOT=Path(__file__).resolve().parent
COMPONENTS=('tools','LVHVBox','mu2e-tracker-lvhv-control-center','analysis')


class SetupError(Exception):
    pass


def run(argv, **kwargs):
    try:
        return subprocess.run([str(x) for x in argv], check=True, text=True,
                              capture_output=True, timeout=kwargs.pop('timeout',30), **kwargs)
    except (OSError,subprocess.SubprocessError) as error:
        raise SetupError(f'{Path(str(argv[0])).name} failed ({type(error).__name__}). '
                         'Check installation/access; captured output was withheld to protect credentials.') from None


def merge(base, overlay):
    result=dict(base)
    for key,value in overlay.items():
        result[key]=merge(result.get(key,{}),value) if isinstance(value,dict) else value
    return result


def configuration(root, explicit=None):
    settings=tomllib.loads((root/'config/defaults.toml').read_text())
    paths=[Path(explicit).expanduser()] if explicit else [
        Path.home()/'.config/mu2e-tracker-commissioning/config.toml',root/'config/local.toml']
    for path in paths:
        if path.is_file():settings=merge(settings,tomllib.loads(path.read_text()))
        elif explicit:raise SetupError(f'Configuration not found: {path}')
    return settings


def relative_path(root, value):
    if not isinstance(value,str) or not value:
        raise SetupError('Expected a nonempty relative path.')
    path=Path(value)
    if path.is_absolute() or '..' in path.parts or value.startswith('~'):
        raise SetupError('Component and Python paths must be relative to this workspace.')
    result=root/path
    if not result.parent.resolve().is_relative_to(root.resolve()):
        raise SetupError('Configured path escapes the commissioning workspace.')
    return result


def sources(root, settings):
    result={name:relative_path(root,settings.get('sources',{}).get(name,name)) for name in COMPONENTS}
    for path in result.values():
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise SetupError('Bundled source directories must not link to external checkouts.')
    return result


def interpreter(root, settings, paths=None):
    return relative_path(root,settings.get('runtime',{}).get('python','.venv/bin/python'))


def secret_path(root, value):
    if not isinstance(value,str) or not value:raise SetupError('Expected a key-file path.')
    path=Path(value).expanduser()
    return path if path.is_absolute() else root/path


def manifest(root):
    data=json.loads((root/'releases.lock.json').read_text())
    if data.get('schema_version')!=3 or set(data['components'])!=set(COMPONENTS):
        raise SetupError('Invalid commissioning source manifest.')
    validate_lock(data['components']['LVHVBox'])
    return data


def source_errors(root, settings, *, check_exports=True):
    errors=[]
    release=manifest(root)
    for name,path in sources(root,settings).items():
        if name=='LVHVBox':
            errors.extend(lvhv_source_errors(root,path,release['components'][name]))
            continue
        for relative in release['components'][name]['required_paths']:
            candidate=path/relative
            if not candidate.is_file():errors.append(f'{name}: missing {relative}')
            elif not candidate.resolve().is_relative_to(root.resolve()):
                errors.append(f'{name}: external source link at {relative}')
    try:
        mapping=TrackerMapping(root/'station_mapping.json')
        paths=sources(root,settings)
        load_connections(relative_path(paths['mu2e-tracker-lvhv-control-center'],settings['gui']['config']),mapping)
        if check_exports:
            for name in sync_csvs(paths['analysis'],mapping):
                errors.append('analysis: stale generated mapping '+name+'; run python3 bootstrap.py --offline')
    except ImportError:
        # The first dry run plans the dependency fetch before its policy reader
        # exists. Report it as missing source; normal bootstrap fetches it first.
        errors.append('LVHVBox: missing trip-reset policy reader; run python3 bootstrap.py')
    except (OSError,ValueError,KeyError,TypeError) as error:
        errors.append('mapping: '+str(error))
    return errors


def register_skills(root):
    for skill in sorted((root/'skills').iterdir()):
        if not (skill/'SKILL.md').is_file():continue
        link=root/'.agents/skills'/skill.name
        if link.is_symlink():
            if link.resolve()!=skill.resolve():raise SetupError(f'Conflicting skill link: {link}')
        elif link.exists():raise SetupError(f'Existing skill catalog entry preserved: {link}')
        else:
            link.parent.mkdir(parents=True,exist_ok=True)
            link.symlink_to(os.path.relpath(skill,link.parent),target_is_directory=True)


def install_environment(root, settings):
    env=root/'.venv'
    if env.is_symlink():raise SetupError('The workspace .venv must not link to another installation.')
    if env.exists() and not (env/'pyvenv.cfg').is_file():
        raise SetupError('Existing non-venv .venv directory preserved.')
    if not env.exists():run([sys.executable,'-m','venv',env],timeout=90)
    python=env/'bin/python'
    prefix=run([python,'-c','import sys;print(sys.prefix)']).stdout.strip()
    if Path(prefix).resolve()!=env.resolve():raise SetupError('Python environment belongs to another installation.')
    lock=sources(root,settings)['mu2e-tracker-lvhv-control-center']/'requirements-lock.txt'
    # All installation is confined to this workspace's own environment.
    run([python,'-m','pip','install','--disable-pip-version-check','-r',lock],timeout=600)


def bootstrap(root, settings, *, offline=False, dry_run=False, install_deps=False):
    if offline and install_deps:
        return {'messages':[], 'errors':['--offline cannot be combined with --install-deps.'], 'dry_run':dry_run}
    release=manifest(root)
    path=sources(root,settings)['LVHVBox']
    messages=['Bundled source: '+name for name in COMPONENTS if name!='LVHVBox']
    try:
        messages.append(ensure_sources(root,path,release['components']['LVHVBox'],
                                       offline=offline,dry_run=dry_run))
    except ValueError as error:
        return {'messages':messages,'errors':[str(error)],'dry_run':dry_run}
    errors=source_errors(root,settings,check_exports=False)
    if dry_run and not offline:
        errors=[error for error in errors if not error.startswith('LVHVBox: missing ')]
    if not errors and not dry_run:
        sync_csvs(sources(root,settings)['analysis'],TrackerMapping(root/'station_mapping.json'),write=True)
        register_skills(root)
        if install_deps:install_environment(root,settings)
    if dry_run:messages.append('Would regenerate analysis mapping CSV views from station_mapping.json.')
    if install_deps and dry_run:messages.append('Would create/update only this workspace .venv from its dependency lock.')
    return {'messages':messages,'errors':errors,'dry_run':dry_run}


def doctor(root, settings):
    checks=[]
    def check(name,status,detail):checks.append(dict(name=name,status=status,detail=str(detail)))
    release=manifest(root)
    errors=source_errors(root,settings)
    failures=[e for e in errors if e.startswith('mapping:')]
    check('station mapping','error' if failures else 'ok','; '.join(failures) if failures else '18 slots, 216 panels; shared mapping and PSU connection profile validated.')
    for name,path in sources(root,settings).items():
        failures=[e for e in errors if e.startswith(name+':')]
        check(name,'error' if failures else 'ok','; '.join(failures) if failures else path)
    pin=release['components']['LVHVBox']
    check('source layout','ok' if not errors else 'error','Workspace-local sources; LVHVBox pinned at '+pin['revision'])
    python=interpreter(root,settings)
    if python.is_file():
        probe=('import sys,importlib.metadata as m,importlib.util,json; '
               'names=["numpy","scipy","pglast","matplotlib","uproot","awkward","Pillow"]; '
               'found={d.metadata["Name"].lower() for d in m.distributions()}; '
               'print(json.dumps({"prefix":sys.prefix,"missing":[n for n in names if n.lower() not in found],'
               '"tkinter":importlib.util.find_spec("tkinter") is not None}))')
        try:
            result=json.loads(run([python,'-c',probe],timeout=15).stdout)
            internal=Path(result['prefix']).resolve()==(root/'.venv').resolve()
            check('Python environment','ok' if internal else 'error',result['prefix'])
            check('GUI dependencies','ok' if not result['missing'] and result['tkinter'] else 'error',result)
        except (SetupError,ValueError) as error:check('GUI dependencies','error',error)
    else:check('Python environment','error','Run python3 bootstrap.py --install-deps')
    try:
        version=run([settings.get('runtime',{}).get('codex','codex'),'--version'],timeout=8).stdout.strip()
        match=re.search(r'(\d+)\.(\d+)\.(\d+)',version)
        compatible=bool(match and tuple(map(int,match.groups()))>=(0,172,0))
        check('Codex CLI','ok' if compatible else 'error',version+'; tested '+release['codex_tested_version'])
    except SetupError as error:check('Codex CLI','error',error)
    for name in ('git','ssh'):check(name,'ok' if shutil.which(name) else 'error',shutil.which(name) or 'Not installed')
    for skill in sorted((root/'skills').iterdir()):
        if (skill/'SKILL.md').is_file():
            link=root/'.agents/skills'/skill.name
            check(skill.name,'ok' if link.is_symlink() and link.resolve()==skill.resolve() else 'error',link)
    profile=settings['profiles'][settings['default_profile']]
    key=secret_path(root,profile['key_file'])
    check('API key file','ok' if key.is_file() else 'warning',f'{key}; presence only, contents not read')
    check('remote services','warning','Network, SSH, database and detector access were not queried.')
    return {'checks':checks,'ok':not any(c['status']=='error' for c in checks)}


def launch_command(root, settings, arguments):
    parser=argparse.ArgumentParser(prog='tracker')
    modes=parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--synthetic',action='store_true')
    modes.add_argument('--live',action='store_true')
    parser.add_argument('--profile',choices=list(settings['profiles']),default=settings['default_profile'])
    parser.add_argument('--model')
    parser.add_argument('--key-file',help='External private env-file path; never supply the key value')
    parser.add_argument('--synthetic-dir')
    parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args(arguments)
    if args.synthetic_dir and not args.synthetic:parser.error('--synthetic-dir requires --synthetic')
    errors=source_errors(root,settings)
    if errors:raise SetupError('; '.join(errors))
    paths=sources(root,settings);gui=paths['mu2e-tracker-lvhv-control-center']
    python=interpreter(root,settings)
    if not python.is_file():raise SetupError('Run python3 bootstrap.py --install-deps first.')
    profile=settings['profiles'][args.profile]
    endpoint=urlsplit(profile['api_base_url'])
    if endpoint.scheme!='https' or not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment:
        raise SetupError('The model endpoint must be credential-free HTTPS without a query or fragment.')
    command=[str(python),str(gui/'lvhv-control-gui.py')]
    if args.synthetic:
        directory=relative_path(root,args.synthetic_dir or 'workspace/synthetic')
        command+=['--synthetic','--synthetic-dir',str(directory)]
    else:
        options=settings['gui']
        command+=['-c',str(relative_path(gui,options['config'])),'--header',str(relative_path(paths['LVHVBox'],options['header'])),'--assistant']
        if options.get('hv_defaults'):command+=['--hv-off-defaults',str(relative_path(gui,options['hv_defaults']))]
        for key in ('ots_instance','ots_ssh','ots_jump'):
            if options.get(key):command+=['--'+key.replace('_','-'),options[key]]
    if profile.get('work'):command.append('--work')
    command+=['--key-file',str(secret_path(root,args.key_file or profile['key_file'])),
              '--api-base-url',profile['api_base_url'],'--model',args.model or profile['model']]
    return command,gui,args.dry_run


def tracker_main(root=ROOT, argv=None):
    args=list(sys.argv[1:] if argv is None else argv)
    config=None
    if '--config' in args:
        i=args.index('--config')
        if i+1==len(args):raise SetupError('--config needs a TOML file path.')
        config=args[i+1];del args[i:i+2]
    settings=configuration(root,config)
    if args and args[0]=='doctor':
        result=doctor(root,settings)
        if '--json' in args:print(json.dumps(result,indent=2))
        else:
            for c in result['checks']:print(f'[{c["status"].upper()}] {c["name"]}: {c["detail"]}')
        return 0 if result['ok'] else 1
    command,cwd,dry=launch_command(root,settings,args)
    if dry:
        print(json.dumps({'argv':command,'cwd':str(cwd),'executed':False},indent=2));return 0
    env=dict(os.environ,MU2E_COMMISSIONING_ROOT=str(root),
             MU2E_ANALYSIS_DIR=str(sources(root,settings)['analysis']),
             MU2E_COMMISSIONING_PYTHON=str(interpreter(root,settings)))
    return subprocess.call(command,cwd=cwd,env=env)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config')
    parser.add_argument('--offline',action='store_true',help='Verify cached sources only; do not access GitHub or package indexes')
    parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--install-deps',action='store_true',help='Install pinned dependencies in this workspace .venv')
    args=parser.parse_args(argv)
    result=bootstrap(ROOT,configuration(ROOT,args.config),offline=args.offline,dry_run=args.dry_run,install_deps=args.install_deps)
    for message in result['messages']:print(message)
    for error in result['errors']:print('BLOCKED: '+error)
    return 1 if result['errors'] else 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except (SetupError,OSError,ValueError) as error:raise SystemExit(str(error))
