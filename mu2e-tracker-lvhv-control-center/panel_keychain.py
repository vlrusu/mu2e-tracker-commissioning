"""Store a scoped Panel Register app key in the macOS login Keychain."""
import hmac
import re
import subprocess
import sys
import threading

SERVICE='org.mu2e.lvhv.panel-register'
ACCOUNT='https://mu2e-panel-register.vadim-l-rusu.chatgpt.site'


def valid_panel_key(value):
    return isinstance(value,str) and re.fullmatch(r'mu2e_(?:read|write)_[a-f0-9]{64}',value) is not None


def panel_key_scope(value):
    if not valid_panel_key(value):return None
    return 'read/write' if value.startswith('mu2e_write_') else 'read-only'


class PanelKeychain:
    def __init__(self,service=SERVICE,account=ACCOUNT,runner=subprocess.run):
        self.service,self.account,self.runner=service,account,runner
        self._lock=threading.RLock()

    def _run(self,command,**kwargs):
        if sys.platform!='darwin':
            raise RuntimeError('Persistent panel keys require macOS Keychain; session-only connection is still available')
        try:
            return self.runner(['/usr/bin/security']+command,text=True,capture_output=True,timeout=20,**kwargs)
        except (OSError,subprocess.TimeoutExpired):
            raise RuntimeError('macOS Keychain is unavailable or its access request timed out') from None

    def load(self):
        with self._lock:return self._load()

    def _load(self):
        result=self._run(['find-generic-password','-a',self.account,'-s',self.service,'-w'])
        if result.returncode==44:  # errSecItemNotFound
            return None
        if result.returncode:
            raise RuntimeError('Could not read the saved panel key; unlock or allow access to macOS Keychain')
        value=result.stdout.strip()
        if not valid_panel_key(value):
            raise RuntimeError('Saved panel key is invalid; replace it using Connect panel notes')
        return value

    def save(self,value):
        with self._lock:self._save(value)

    def _save(self,value):
        if not valid_panel_key(value):
            raise ValueError('Invalid Panel Register key format')
        # Interactive security accepts commands on stdin. The strict token
        # alphabet makes this data-only; it never appears in process arguments.
        # Service/account are fixed by the app (tests use safe synthetic names).
        if any(not re.fullmatch(r'[A-Za-z0-9.:/_-]+',s) for s in (self.service,self.account)):
            raise ValueError('Invalid Keychain service/account identifier')
        command='add-generic-password -U -a '+self.account+' -s '+self.service+' -w '+value+'\n'
        result=self._run(['-i'],input=command)
        # Interactive mode may exit zero after a command error; verify the
        # actual saved value without printing either copy or the command output.
        if result.returncode or not hmac.compare_digest(self.load() or '',value):
            raise RuntimeError('Could not save the panel key in macOS Keychain')

    def forget(self):
        with self._lock:self._forget()

    def _forget(self):
        result=self._run(['delete-generic-password','-a',self.account,'-s',self.service])
        if result.returncode not in (0,44):
            raise RuntimeError('Could not remove the saved panel key from macOS Keychain')
