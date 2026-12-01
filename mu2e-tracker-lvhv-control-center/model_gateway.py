"""Nonsecret model endpoint/profile settings; secrets stay in selected env files."""
import hashlib
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit

OPENAI_BASE_URL='https://api.openai.com/v1'
WORK_BASE_URL='https://litellm.fnal.gov/v1'
OPENAI_MODEL='gpt-6.1-sol'
WORK_MODEL='azure/gpt-6.1-sol'
CONFIG_HOME=Path.home()/'.config/mu2e-tracker-commissioning'
OPENAI_KEY_FILE=str(CONFIG_HOME/'.env.openai')
WORK_KEY_FILE=str(CONFIG_HOME/'.env.work')


def api_base_url(value):
    if not isinstance(value,str) or any(c.isspace() for c in value):
        raise ValueError('API base URL must be a URL without whitespace')
    try:
        parts=urlsplit(value)
        host=parts.hostname
        port=parts.port
    except ValueError:
        raise ValueError('Invalid API base URL') from None
    if not host or parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise ValueError('API base URL must not contain credentials, query parameters or fragments')
    if parts.scheme!='https' and not (parts.scheme=='http' and host in ('localhost','127.0.0.1','::1')):
        raise ValueError('Use HTTPS for a remote model gateway; HTTP is allowed only for loopback development')
    return urlunsplit((parts.scheme,parts.netloc,parts.path.rstrip('/'),'',''))


def state_path(root,base_url):
    base_url=api_base_url(base_url)
    name='.project-agent-state.json'
    if base_url!=OPENAI_BASE_URL:
        suffix=hashlib.sha256(base_url.encode()).hexdigest()[:12]
        name='.project-agent-'+suffix+'-state.json'
    return Path(root)/name


def configure_profile(args):
    work=getattr(args,'work',False)
    args.api_base_url=api_base_url(getattr(args,'api_base_url',None) or (WORK_BASE_URL if work else OPENAI_BASE_URL))
    args.key_file=getattr(args,'key_file',None) or (WORK_KEY_FILE if work else OPENAI_KEY_FILE)
    args.api_key_env=getattr(args,'api_key_env',None) or 'OPENAI_API_KEY'
    args.model=getattr(args,'model',None) or (WORK_MODEL if work else OPENAI_MODEL)
    return args
