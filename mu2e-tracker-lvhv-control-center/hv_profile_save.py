"""Export GUI checkbox selections as reloadable HV exclusion profiles."""
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile


def profile_from_selections(rows):
    # Profiles list OFF channels, so unchecked boxes must be written. Keep
    # unloaded PSUs entirely unchecked if this profile is later used with more
    # connections than the current GUI contains.
    profile={'off':[], 'hosts':{'psu%d'%p:list(range(12)) for p in range(18)},
             'stations':{}, 'slots':{}}
    seen=set()
    for host,selected in rows:
        match=re.fullmatch(r'psu(0|[1-9]|1[0-7])',host) if isinstance(host,str) else None
        if not match or host in seen or len(selected)!=12 or any(type(value) is not bool for value in selected):
            raise ValueError('Expected unique PSU0–17 rows with twelve HV checkbox values each')
        seen.add(host)
        profile['hosts'][host]=[channel for channel,checked in enumerate(selected) if not checked]
    if not seen:
        raise ValueError('There are no HV checkbox rows to save')
    return profile


def save_profile(path, profile):
    path=Path(path).expanduser().absolute()
    if path.suffix.casefold()!='.json':
        raise ValueError('Save the HV profile with a .json extension')
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError('Choose a regular JSON file, not a link or directory')
    content=json.dumps(profile,indent=2,allow_nan=False)+'\n'
    backup=None
    fd,temp_path=tempfile.mkstemp(prefix='.'+path.name+'.',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as output:
            output.write(content)
            output.flush();os.fsync(output.fileno())
        if path.exists():
            mode=stat.S_IMODE(path.stat().st_mode)
            stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            backup=path.with_name(path.name+'.before-save-'+stamp)
            shutil.copy2(path,backup)
            os.chmod(temp_path,mode)
        os.replace(temp_path,path)
    finally:
        if os.path.exists(temp_path):os.unlink(temp_path)
    return dict(path=str(path),backup=str(backup) if backup else None)
