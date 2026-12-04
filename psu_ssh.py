"""Explicit PSU transport routes; SSH config files never select these endpoints."""
import getpass
from pathlib import Path
import re
import shlex

ROOT = Path(__file__).resolve().parent


def validate_hostname(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?',value):
        raise ValueError('Expected an explicit PSU/gateway DNS hostname or IPv4 address')
    return value


def _user(value):
    value = getpass.getuser() if value is None else value
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*\$?',value):
        raise ValueError('Invalid SSH username')
    return value


def _port(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise ValueError('SSH port must be an integer from 1 to 65535')
    return value


def _identity(value):
    if value is None:
        return None
    if not isinstance(value,str) or not value.strip() or any(c in value for c in ('\n','\r','\x00','%')):
        raise ValueError('Invalid SSH identity-file path')
    path=Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError('SSH identity-file paths must be absolute or start with ~/')
    return str(path)


def _control_path(value):
    if value is None:
        return None
    # Store the resolved socket path printed by ssh -G. Percent tokens would
    # also be interpreted by the outer SSH client's ProxyCommand expansion.
    if not isinstance(value,str) or not value.strip() or any(c in value for c in ('\n','\r','\x00','%')):
        raise ValueError('Expected a resolved SSH control socket path (no percent tokens)')
    path=Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError('SSH control socket paths must be absolute or start with ~/')
    return str(path)


def normalize_ssh(settings):
    fields={'user','port','gateway','identity_file','gssapi_authentication','gssapi_delegate_credentials'}
    if not isinstance(settings,dict) or set(settings)!=fields:
        raise ValueError('Expected explicit PSU SSH user, port, gateway, identity and GSSAPI settings')
    result=dict(settings,user=_user(settings['user']),port=_port(settings['port']),
                identity_file=_identity(settings['identity_file']))
    for field in ('gssapi_authentication','gssapi_delegate_credentials'):
        if type(result[field]) is not bool:
            raise ValueError(field+' must be true or false')
    gateway=settings['gateway']
    if gateway is not None:
        required={'hostname','user','port','identity_file'}
        if not isinstance(gateway,dict) or not required <= set(gateway) <= required | {'control_path'}:
            raise ValueError('Expected gateway hostname, user, port, identity_file and optional control_path (or null gateway)')
        result['gateway']=dict(hostname=validate_hostname(gateway['hostname']),user=_user(gateway['user']),
                               port=_port(gateway['port']),identity_file=_identity(gateway['identity_file']),
                               control_path=_control_path(gateway.get('control_path')))
    return result


def ssh_command(connection, *, options=(), remote=(), timeout=10):
    """Return argv, preserving a logical PSU label separately from its DNS route."""
    hostname=validate_hostname(connection['hostname'])
    if type(timeout) is not int or timeout <= 0:
        raise ValueError('SSH timeout must be a positive integer')
    settings=normalize_ssh(connection['ssh'])
    def endpoint(user,port,identity):
        command=['ssh','-F','/dev/null','-l',user,'-p',str(port),
                 '-o','BatchMode=yes','-o','ConnectTimeout='+str(timeout),'-o','ConnectionAttempts=1',
                 '-o','GSSAPIAuthentication='+('yes' if settings['gssapi_authentication'] else 'no'),
                 '-o','GSSAPIDelegateCredentials='+('yes' if settings['gssapi_delegate_credentials'] else 'no')]
        if identity:
            command+=['-i',identity]
        return command
    command=endpoint(settings['user'],settings['port'],settings['identity_file'])
    gateway=settings['gateway']
    if gateway is not None:
        jump=endpoint(gateway['user'],gateway['port'],gateway['identity_file'])
        if gateway['control_path'] is not None:
            # Reuse a user-owned gateway master, without creating/terminating
            # it. OpenSSH falls back to a fresh connection if it is unavailable.
            jump+=['-S',gateway['control_path'],'-o','ControlMaster=no']
        jump+=['-W','%h:%p',gateway['hostname']]
        command+=['-o','ProxyCommand='+shlex.join(jump)]
    else:
        command+=['-o','ProxyCommand=none']
    return command+list(options)+[hostname]+list(remote)


def configured_psu(label):
    """Resolve the launcher's application profile without network IO."""
    from bootstrap import configuration,sources,relative_path
    from tracker_mapping import load_connections
    settings=configuration(ROOT)
    profile=relative_path(sources(ROOT,settings)['mu2e-tracker-lvhv-control-center'],settings['gui']['config'])
    matches=[c for c in load_connections(profile)['connections'] if c['host']==label]
    if len(matches)!=1:
        raise ValueError('No unique configured transport for '+label)
    return matches[0]
