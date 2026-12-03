"""Tk assistant pane. Only the operator's Execute button can start a proposal."""
import datetime
import json
import re
from pathlib import Path
import sys
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText
import webbrowser

from assistant_core import Conversation, fingerprint, prepare_hv, prepare_trip_reset, read_key, validate_approval
from assistant_selection import selection_from_hv
from assistant_sources import PANEL_ORIGIN, Sources
from panel_keychain import PanelKeychain, valid_panel_key, panel_key_scope
from model_gateway import OPENAI_BASE_URL,WORK_BASE_URL,state_path as gateway_state_path


def bind_chat_input(widget, send):
    def submit(event=None):
        send()
        return 'break'  # Prevent Text's default newline after submitting.
    widget.bind('<Return>', submit)
    widget.bind('<Control-Return>', submit)
    if sys.platform == 'darwin':
        widget.bind('<Command-Return>', submit)
    widget.bind('<Shift-Return>', lambda event: None)


def ots_approval_summary(checks):
    """Show current DAQ context; Running is permitted, not a power interlock."""
    if len(checks) != 2 or {check.get('subsystem') for check in checks} != {'tracker', 'trigger'}:
        raise ValueError('Tracker and trigger OTS context must both be available')
    lines = []
    for check in checks:
        state = check.get('state', {})
        current = state.get('current_state')
        if not isinstance(current, str) or not current.strip() or not check.get('persisted_groups'):
            raise ValueError('Current OTS state or persisted active groups unavailable; no command sent')
        if str(state.get('in_transition')) != '0':
            raise ValueError('OTS transition active or unknown; wait for it to finish and request a fresh preview')
        lines.append('%s/%s: %s · %s\nRead at %s' % (
            check.get('instance', 'OTS'), check['subsystem'], current,
            state.get('run_number') or 'run number unavailable',
            check.get('checked_at', 'time unavailable')))
    return '\n'.join(lines)


class AssistantPane(ttk.Frame):
    def __init__(self, parent, app, options):
        super().__init__(parent, padding=10, width=450)
        self.app, self.options = app, options
        self.pending = None
        self.busy = self.closing = self.sequence_active = self.stop_requested = False
        self.active_row = None
        self.targets = []
        self.conversation = None
        synthetic=getattr(options,'synthetic',False)
        if synthetic:
            from synthetic_mode import SyntheticKeychain,SyntheticSources
            self.panel_key_store=SyntheticKeychain()
        else:self.panel_key_store=PanelKeychain()
        self.panel_auth_generation=0
        self.panel_key_busy=False
        service_file = Path(__file__).with_name('.panel-service.json')
        service_token = ''
        panel_backend=getattr(app,'panel_backend',None)
        if not synthetic and panel_backend is None:
            from panel_database import PanelDatabase
            panel_backend=PanelDatabase()
        if not synthetic and panel_backend is None and service_file.is_file():
            try:
                service_token = json.loads(service_file.read_text()).get('service_token', '')
            except (OSError, ValueError, AttributeError):
                pass  # OTS and HV previews remain usable without panel access.
        if synthetic:
            self.sources=SyntheticSources(options.synthetic_dir,{config['slot']:connection for config,connection in app.connections})
        else:
            self.sources = Sources(service_token=service_token, ssh_target=options.ots_ssh,
                                   ssh_jump=options.ots_jump,panel_key_store=self.panel_key_store,panel_backend=panel_backend,
                                   psu_connections={config['host']:config for config,_ in app.connections})
        if synthetic and panel_backend is not None:
            self.sources.panel=panel_backend.panel
            self.sources.update_panel_note=panel_backend.update_panel_note
        self.header = ttk.Frame(self)
        self.header.pack(fill='x')
        self.exit_button = ttk.Button(self.header, text='Exit', command=app.close)
        self.exit_button.pack(side='right')
        app.exit_button = self.exit_button
        self.title_label = ttk.Label(self.header, text='SYNTHETIC — no hardware' if synthetic else 'Mu2e assistant',
                                     font=('', 15, 'bold'))
        self.title_label.pack(side='left')
        project_mode=getattr(options,'assistant_engine','project')=='project'
        ttk.Label(self, text='Mu2e DAQ project · analysis, code, OTS and detector status' if project_mode
                  else 'Ask about OTS, panel notes or HV targets.',wraplength=420).pack(anchor='w')
        endpoint=getattr(options,'api_base_url',OPENAI_BASE_URL)
        provider='FNAL LiteLLM' if endpoint==WORK_BASE_URL else ('OpenAI' if endpoint==OPENAI_BASE_URL else endpoint)
        ttk.Label(self,text=provider+' · '+options.model,wraplength=420).pack(anchor='w')
        bar = ttk.Frame(self)
        bar.pack(fill='x', pady=6)
        if panel_backend is not None and hasattr(app,'panel_register'):
            ttk.Button(bar, text='Open Panel Register', command=lambda: app.notebook.select(app.panel_register)).pack(side='left')
        elif panel_backend is None:
            ttk.Button(bar, text='Connect panel notes', command=self.connect_panels,state='disabled' if synthetic else 'normal').pack(side='left')
            ttk.Button(bar, text='Forget key', command=self.forget_panel_key,state='disabled' if synthetic else 'normal').pack(side='left',padx=4)
        self.new_button = ttk.Button(bar, text='New chat', command=self.new_chat)
        self.new_button.pack(side='left', padx=6)
        self.panel_key_status=ttk.Label(self,text='Panel notes: synthetic fixtures only' if synthetic else
            ('Panel notes: PostgreSQL via SSH (same as Panel Register tab)' if panel_backend is not None else 'Panel notes: checking saved key…'),wraplength=420)
        self.panel_key_status.pack(anchor='w')
        ttk.Label(self, text='Conversation (read-only)').pack(anchor='w')
        self.chat = ScrolledText(self, wrap='word', height=17, width=52, state='disabled',
                                 background='#20252b', foreground='#f2f5f7',
                                 selectbackground='#285d8f', selectforeground='#ffffff',
                                 relief='flat', padx=8, pady=8)
        self.chat.pack(fill='both', expand=True)
        ttk.Label(self, text='Message · Enter to send; Shift+Enter for a new line',
                  wraplength=420).pack(anchor='w', pady=(8, 2))
        self.input = tk.Text(self, height=3, width=52, wrap='word',
                             background='#101820', foreground='#ffffff',
                             insertbackground='#ffffff', selectbackground='#285d8f',
                             selectforeground='#ffffff', highlightthickness=2,
                             highlightbackground='#6e8da3', highlightcolor='#60a5fa',
                             relief='solid', borderwidth=1, padx=8, pady=8)
        self.input.pack(fill='x', pady=(0, 4))
        bind_chat_input(self.input, self.send)
        self.send_button = ttk.Button(self, text='Send', command=self.send)
        self.send_button.pack(anchor='e')
        self.cancel_work_button=ttk.Button(self,text='Cancel agent work',command=self.cancel_agent_work,state='disabled')
        self.cancel_work_button.pack(anchor='e',pady=(3,0))
        self.preview = ScrolledText(self, wrap='word', height=8, width=52, state='disabled')
        self.preview.pack(fill='x', pady=8)
        self.ready = tk.BooleanVar(value=False)
        ttk.Checkbutton(self, text='I checked these simulation targets' if synthetic else 'I checked detector conditions\nand these exact targets',
                        variable=self.ready).pack(anchor='w')
        controls = ttk.Frame(self)
        controls.pack(fill='x', pady=5)
        self.execute = ttk.Button(controls, text='Execute simulation' if synthetic else 'Execute HV preview', state='disabled', command=self.approve)
        self.execute.pack(side='left')
        self.stop_button = ttk.Button(controls, text='Stop sequence', state='disabled', command=self.stop)
        self.stop_button.pack(side='left', padx=6)
        self.status = ttk.Label(self, text='HV ramps use Execute preview. Restricted project actions show an approval request.', wraplength=420)
        self.status.pack(fill='x')
        self.append('Assistant', 'Type in the bordered Message box below, then press Enter or click Send.')
        self.after_idle(self.input.focus_set)
        if not synthetic and panel_backend is None:self.after_idle(self.restore_panel_key)

    def enqueue(self, callback):
        self.app.queue.put_nowait(((lambda widget: callback(), self),))

    def project_progress(self,text):
        def show():
            self.append('Agent',text)
            self.status.configure(text=text[:160])
        self.enqueue(show)

    def project_status(self,text):
        self.enqueue(lambda:self.status.configure(text=text) if not self.closing else None)

    def project_request(self,method,params):
        """Worker waits for a nonmodal UI answer; elapsed time never approves."""
        from project_agent_dialog import default_response,request_dialog
        done=threading.Event()
        answer={}
        def complete(value):
            answer['value']=value
            self.project_dialog_cancel=None
            done.set()
        def show():
            if self.closing or done.is_set():
                complete(default_response(method))
                return
            self.project_dialog_cancel=request_dialog(self,method,params,complete)
        self.enqueue(show)
        while not done.wait(0.25):
            conversation=self.conversation
            if self.closing or conversation is None or conversation.interrupted.is_set():
                done.set()
                self.enqueue(self.cancel_project_dialog)
                return default_response(method)
        return answer.get('value',default_response(method))

    def cancel_project_dialog(self):
        cancel=getattr(self,'project_dialog_cancel',None)
        if cancel is not None:
            self.project_dialog_cancel=None
            try:cancel()
            except tk.TclError:pass

    def cancel_agent_work(self):
        conversation=self.conversation
        if conversation is not None and hasattr(conversation,'interrupt'):
            conversation.interrupt()
            self.cancel_project_dialog()
            self.status.configure(text='Cancelling agent work; completed files and outputs are retained.')

    def call_on_ui(self, callback):
        """Wait for a short Tk callback; a timed-out queued action is cancelled."""
        done=threading.Event();gate=threading.Lock();result={}
        def apply():
            with gate:
                if result.get('cancelled'):
                    done.set();return
                try:result['value']=callback()
                except Exception as error:result['error']=error
                finally:done.set()
        self.enqueue(apply)
        if not done.wait(10):
            with gate:
                if not done.is_set():
                    result['cancelled']=True
                    raise RuntimeError('Display update timed out; checkbox change was cancelled')
        if 'error' in result:raise result['error']
        return result['value']

    def apply_measured_hv_selection(self, readback, captured):
        # Only Tk BooleanVars change here. Checkbutton commands are not invoked.
        if self.closing or self.sequence_active:
            raise ValueError('Display closing or HV sequence active; selection not changed')
        current=self.inventory()
        if fingerprint(current)!=fingerprint(captured):
            raise ValueError('Display selections/targets changed while reading HV; ask again')
        result=selection_from_hv(readback,current)
        changes=[]
        for row in self.app.hv_rows:
            if len(row.checkboxes.widgets)!=12:
                raise ValueError('Expected twelve HV checkboxes per PSU; selection not changed')
            selected=set(result['selection'][row.subconfig['host']])
            changes.extend((box.variable,box.variable.get(),i in selected) for i,box in enumerate(row.checkboxes.widgets))
        try:
            for variable,old,new in changes:variable.set(new)
        except Exception:
            for variable,old,new in changes:
                try:variable.set(old)
                except Exception:pass
            raise RuntimeError('Checkbox update failed; previous selections were restored where possible') from None
        self.pending=None;self.ready.set(False);self.execute.configure(state='disabled')
        self.show_preview('HV checkboxes updated from measured voltage; no ramp started.')
        self.app.notebook.select(self.app.hv_frame)
        self.status.configure(text='%d checked at >=%g V; %d unknown/stale unchecked. No hardware changes.' %
                              (result['selected_count'],result['threshold_v'],result['unknown_count']))
        return result,self.inventory()

    def artifact_context(self):
        from project_agent import WORKSPACES
        roots=list(WORKSPACES)
        agent_roots=getattr(self.conversation,'roots',None)
        if isinstance(agent_roots,(list,tuple)) and agent_roots:roots=list(agent_roots)
        if getattr(getattr(self,'options',None),'synthetic',False):roots=[Path(self.options.synthetic_dir)]
        return roots,getattr(self.conversation,'cwd',self.sources.local_root)

    def show_image(self,path):
        """Tk-thread-only local image viewer with duplicate/update handling."""
        from analysis_artifacts import IMAGE_EXTENSIONS,resolve_artifact,preview_artifact
        if self.closing:raise ValueError('Display is closing')
        roots,base=self.artifact_context()
        path=resolve_artifact(path,roots,base)
        if path.suffix.lower() not in IMAGE_EXTENSIONS:
            raise ValueError('Show image accepts PNG, JPEG, GIF or WebP files')
        stat=path.stat()
        if stat.st_size>32000000:raise ValueError('Image exceeds the 32 MB preview limit')
        signature=(stat.st_mtime_ns,stat.st_size)
        if not hasattr(self,'image_previews'):self.image_previews={}
        previous=self.image_previews.get(path)
        if previous:
            old_signature,window=previous
            try:
                if window.winfo_exists():
                    if old_signature==signature:
                        window.deiconify();window.lift()
                        return dict(displayed=window.preview_kind=='image',path=str(path),reused=True)
                    window.destroy()
            except tk.TclError:pass
        window=preview_artifact(self,path)
        self.image_previews[path]=(signature,window)
        window.lift()
        return dict(displayed=window.preview_kind=='image',path=str(path),reused=False)

    def show_answer_images(self,text):
        if not re.search(r'\.(?:png|jpe?g|gif|webp)\b',text,re.I):return
        from analysis_artifacts import answer_images
        roots,base=self.artifact_context()
        for path in answer_images(text,roots,base):
            try:self.show_image(str(path))
            except (OSError,ValueError,tk.TclError) as error:
                self.status.configure(text='Plot saved, but its preview could not open: '+str(error))

    def append(self, who, text):
        if self.closing:
            return
        self.chat.configure(state='normal')
        self.chat.insert('end',who+'\n')
        start=self.chat.index('end-1c')
        self.chat.insert('end',text+'\n\n')
        from analysis_artifacts import local_artifact_links,preview_artifact
        roots,base=self.artifact_context()
        for first,last,path in local_artifact_links(text,roots,base=base):
            tag='artifact_'+str(len(self.chat.tag_names()))
            self.chat.tag_add(tag,start+'+%dc'%first,start+'+%dc'%last)
            self.chat.tag_configure(tag,foreground='#80bfff',underline=True)
            self.chat.tag_bind(tag,'<Button-1>',lambda event,path=path:
                self.show_image(str(path)) if path.suffix.lower() in ('.png','.jpg','.jpeg','.gif','.webp') else preview_artifact(self,path))
        self.chat.see('end')
        self.chat.configure(state='disabled')

    def new_chat(self):
        if self.busy or self.sequence_active:
            return
        if self.conversation:
            if hasattr(self.conversation,'reset'):
                self.conversation.reset()
                self.conversation=None
            else:self.conversation.history.clear()
        elif getattr(self.options,'assistant_engine','project')=='project':
            from project_agent import APP_ROOT
            root=Path(self.options.synthetic_dir) if getattr(getattr(self,'options',None),'synthetic',False) else APP_ROOT
            gateway_state_path(root,getattr(self.options,'api_base_url',OPENAI_BASE_URL)).unlink(missing_ok=True)
        self.pending = None
        self.execute.configure(state='disabled')
        self.ready.set(False)
        self.chat.configure(state='normal')
        self.chat.delete('1.0', 'end')
        self.chat.configure(state='disabled')
        self.show_preview('No pending HV proposal.')

    def connect_panels(self):
        if getattr(getattr(self,'options',None),'synthetic',False):return
        if self.busy or self.panel_key_busy:
            return
        webbrowser.open(PANEL_ORIGIN+'/app-access')
        token = simpledialog.askstring('Panel notes access',
            'Create a read/write key or 7-day read/write grant on App access to save notes, or choose read-only access, then paste it here.\n'
            'The key will be remembered securely in macOS Keychain.', show='*', parent=self)
        if token:
            token = token.strip()
            if not valid_panel_key(token):
                self.append('Connection', 'Invalid app grant format.')
                return
            self.panel_auth_generation+=1
            generation=self.panel_auth_generation
            self.sources.read_token = token
            self.sources.panel_key_store=self.panel_key_store
            self.panel_key_busy=True
            self.panel_key_status.configure(text='Panel notes: saving key to macOS Keychain…')
            def save():
                try:
                    self.panel_key_store.save(token)
                    text='Panel key saved in macOS Keychain ('+panel_key_scope(token)+'). It will be reused after relaunch; the next panel request verifies server access.'
                except (RuntimeError,ValueError):
                    text='Connected for this session, but Keychain save failed. Unlock/allow Keychain access and connect again to remember it.'
                self.enqueue(lambda:self.panel_key_saved(generation,text))
            threading.Thread(target=save,daemon=True).start()

    def panel_key_saved(self,generation,text):
        if not self.closing and generation==self.panel_auth_generation:
            self.panel_key_busy=False
            self.panel_key_status.configure(text=text)
            self.append('Connection',text)

    def restore_panel_key(self):
        generation=self.panel_auth_generation
        def restore():
            try:
                token=self.panel_key_store.load()
                text='Panel notes: '+panel_key_scope(token)+' key loaded from Keychain.' if token else 'Panel notes: connect once to save an app key.'
            except RuntimeError:
                token=None;text='Panel notes: Keychain unavailable; connect to load a key for this session.'
            def finish():
                if self.closing or generation!=self.panel_auth_generation:return
                if token:self.sources.read_token=token
                self.panel_key_status.configure(text=text)
            self.enqueue(finish)
        threading.Thread(target=restore,daemon=True).start()

    def forget_panel_key(self):
        if getattr(getattr(self,'options',None),'synthetic',False):return
        if self.busy or self.panel_key_busy:return
        self.panel_auth_generation+=1
        generation=self.panel_auth_generation
        self.sources.read_token=''
        self.sources.panel_key_store=None  # Do not lazily reload during removal.
        self.panel_key_busy=True
        def forget():
            try:
                self.panel_key_store.forget()
                text='Saved panel key removed from this Mac. Revoke it on the Panel Register App access page to invalidate it on the server.'
            except RuntimeError:
                text='Session key cleared, but Keychain removal failed. Unlock Keychain and try Forget key again.'
            self.enqueue(lambda:self.panel_key_saved(generation,text))
        threading.Thread(target=forget,daemon=True).start()

    def inventory(self):
        # Called ONLY on the Tk thread. No queries or blocking hardware IO.
        result = []
        from PowerSupplyServerConnection import require_trip_reset_allowed
        for row in self.app.hv_rows:
            selected = [i for i, box in enumerate(row.checkboxes.widgets) if box.variable.get()]
            allowed = self.app.assistant_allowed(row.subconfig)
            try:
                target = float(row.setpoint.get())
                if not __import__('math').isfinite(target):
                    target = None
            except ValueError:
                target = None
            blocked={}
            for channel in range(12):
                try:require_trip_reset_allowed(row.connection,channel)
                except PermissionError as error:blocked[channel]=str(error)
            result.append(dict(host=row.subconfig['host'],slot=row.subconfig['slot'],
                station=row.subconfig['station'],selected=selected,allowed=allowed,target=target,
                profile_valid=row.hv_defaults_valid,connected=row.connection.monitoring_state[0],
                busy=row.operation is not None or self.app.lv_actions.lock.locked(),
                hv_trip_indicators=[dot.color for dot in row.dots.dots],
                trip_reset_blocked=blocked,
                readback_provenance='Last displayed monitoring colours; numeric voltage/current and sample time unavailable'))
        return result

    def send(self):
        if self.closing:
            return
        if self.busy or self.sequence_active:
            self.status.configure(text='An HV sequence is active; wait for it to finish.' if self.sequence_active
                                  else 'Still working on your previous question…')
            return
        message = self.input.get('1.0', 'end').strip()
        if not message:
            self.status.configure(text='Type your question in the bordered Message box above Send.')
            return
        try:
            inventory = self.inventory()
        except Exception as error:
            self.status.configure(text='Could not read the display (%s); your message has been kept.' % type(error).__name__)
            return
        self.input.delete('1.0', 'end')
        self.pending = None
        self.ready.set(False)
        self.execute.configure(state='disabled')
        self.show_preview('No pending HV proposal.')
        captured_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.busy = True
        cancel=getattr(self,'cancel_work_button',None)
        if cancel is not None and getattr(self.options,'assistant_engine','project')=='project':
            cancel.configure(state='normal')
        self.send_button.configure(state='disabled')
        self.new_button.configure(state='disabled')
        self.status.configure(text='Reading evidence…')
        self.append('You', message)

        def worker():
            proposals = []
            def dispatch(name, args):
                if self.closing:
                    raise RuntimeError('App closing')
                if name == 'get_display':
                    return {'source':'SYNTHETIC GUI capture' if getattr(getattr(self,'options',None),'synthetic',False) else 'GUI fields captured when Send was clicked','captured_at':captured_at,'rows':inventory}
                if name == 'show_image':
                    return self.call_on_ui(lambda:self.show_image(args['path']))
                if name == 'list_local_files':
                    return self.sources.list_local_files(**args)
                if name == 'read_local_file':
                    return self.sources.read_local_file(**args)
                if name == 'lookup_mapping':
                    return self.sources.lookup_mapping(**args)
                if name == 'read_ots':
                    return self.sources.read_ots(**args)
                if name == 'read_run_hv':
                    self.enqueue(lambda: self.status.configure(text='Reading PostgreSQL run times and measured HV…'))
                    return self.sources.read_run_hv(**args)
                if name == 'read_current_hv':
                    return self.sources.read_current_hv(**args)
                if name == 'read_hv_history':
                    self.enqueue(lambda: self.status.configure(text='Reading intervening HV history and saving full samples…'))
                    return self.sources.read_hv_history(**args)
                if name == 'describe_archive':
                    return self.sources.describe_archive()
                if name == 'query_archive_sql':
                    return self.sources.query_archive_sql(**args)
                if name == 'select_hv_on':
                    if proposals:
                        raise ValueError('A ramp preview already exists; request the checkbox change separately')
                    self.enqueue(lambda: self.status.configure(text='Reading measured HV to update checkboxes only…'))
                    readback=self.sources.read_current_hv(**args)
                    result,updated=self.call_on_ui(lambda: self.apply_measured_hv_selection(readback,inventory))
                    inventory[:]=updated
                    result.update(archive_source=readback['archive_source'],mapping_provenance=readback['mapping_provenance'])
                    return result
                if name == 'search_panels':
                    return self.sources.panel(name, {'query':args['query'],'limit':50})
                if name == 'get_panel':
                    return self.sources.panel(name, args)
                if name == 'update_panel_note':
                    self.enqueue(lambda:self.status.configure(text='Saving the requested panel note with a revision check…'))
                    return self.sources.update_panel_note(**args)
                if name == 'prepare_hv':
                    if proposals:
                        raise ValueError('Only one proposal per question; ask separately for another action')
                    proposal = prepare_hv(inventory, **args)
                    proposals.append(proposal)
                    return proposal.public()
                if name == 'prepare_trip_reset':
                    if proposals:raise ValueError('Only one hardware preview per question')
                    captured=self.call_on_ui(self.inventory)
                    proposal=prepare_trip_reset(captured,**args)
                    proposals.append(proposal)
                    return proposal.public()
                raise ValueError('Tool is not available')
            try:
                if self.conversation is None:
                    key=read_key(self.options.key_file,env_var=getattr(self.options,'api_key_env','OPENAI_API_KEY'),prefer_file=True)
                    endpoint=getattr(self.options,'api_base_url',OPENAI_BASE_URL)
                    synthetic=getattr(getattr(self,'options',None),'synthetic',False)
                    if getattr(self.options,'assistant_engine','project')=='tools' and not synthetic:
                        self.conversation=Conversation(key,self.options.model,api_base_url=endpoint)
                    else:
                        from project_agent import ProjectConversation
                        extra={}
                        if synthetic:
                            root=Path(self.options.synthetic_dir)
                            extra=dict(cwd=root,roots=[root],state_path=root/'.project-agent-state.json',synthetic=True)
                        self.conversation=ProjectConversation(key,self.options.model,
                            on_progress=self.project_progress,on_request=self.project_request,api_base_url=endpoint,
                            on_status=self.project_status,**extra)
                answer = self.conversation.ask(message, dispatch)
                self.enqueue(lambda: self.finish_answer(answer, proposals))
            except Exception as error:
                # No request objects, headers, response bodies or key values are displayed.
                safe = str(error) if isinstance(error, (RuntimeError, ValueError)) else 'Assistant unavailable; check API credentials and connectivity.'
                self.enqueue(lambda text=safe: self.finish_answer(text, []))
        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError:
            self.finish_answer('Could not start the assistant worker. Please try again.', [])

    def show_preview(self, text):
        self.preview.configure(state='normal')
        self.preview.delete('1.0', 'end')
        self.preview.insert('end', text)
        self.preview.configure(state='disabled')

    def finish_answer(self, answer, proposals):
        if self.closing:
            return
        self.busy = False
        cancel=getattr(self,'cancel_work_button',None)
        if cancel is not None:cancel.configure(state='disabled')
        self.send_button.configure(state='normal')
        self.new_button.configure(state='normal')
        self.status.configure(text='Ready. Preview approval expires after two minutes.')
        self.append('Assistant', answer)
        self.show_answer_images(answer)
        if proposals:
            self.pending = proposals[0]
            lines = ['[SYNTHETIC — memory only]' if getattr(getattr(self,'options',None),'synthetic',False) else '[AFFECTS LV/HV OR DETECTOR HARDWARE]',
                     'HV %s · %d PSU(s), %d channel(s)' % (self.pending.direction, len(self.pending.targets), sum(len(t.channels) for t in self.pending.targets))]
            for target in self.pending.targets:
                if self.pending.direction=='reset_trip':
                    lines.append('%s · ch %s: DAC zero → wait 3 seconds → reset trip → verify clear; no ramp up.'%(target.host,','.join(map(str,target.channels))))
                else:
                    lines.append('%s · ch %s → %g V%s' % (target.host, ','.join(map(str,target.channels)), target.voltage,
                        ' then DAC zero' if self.pending.direction == 'down' else ''))
            if self.pending.direction=='reset_trip':
                lines+=['Channels reset sequentially after fresh trip/guard checks under a PSU lock.',
                        'Fixed 3-second delay, not a measured-zero voltage check. Checkboxes do not select reset targets.']
            lines += ['Only listed channels will be touched. PSUs run sequentially.',
                      'Stop cancels remaining work; completed settings are retained.',
                      'No automatic rollback/retry. Verify trip status and measured voltage after resetting.' if self.pending.direction=='reset_trip' else
                      'No automatic rollback/retry. Verify readbacks; use a fresh Down proposal to lower HV.']
            self.show_preview('\n'.join(lines))
            self.execute.configure(text='Execute simulation' if getattr(getattr(self,'options',None),'synthetic',False) else ('Execute trip reset' if self.pending.direction=='reset_trip' else 'Execute HV preview'))
            self.execute.configure(state='normal')

    def approve(self):
        if self.busy or self.sequence_active or self.pending is None or self.closing:
            return
        if not self.ready.get():
            self.status.configure(text='Check detector conditions and the exact target list before executing.')
            return
        proposal = self.pending
        try:
            validate_approval(proposal, self.inventory())
        except ValueError as error:
            self.status.configure(text=str(error))
            self.pending = None
            self.execute.configure(state='disabled')
            return
        self.execute.configure(state='disabled')
        self.busy = True
        self.status.configure(text='Checking current OTS state; no hardware commands sent…')
        def preflight():
            try:
                checks = [self.sources.read_ots(self.options.ots_instance, part, '') for part in ('tracker','trigger')]
                summary = ots_approval_summary(checks)
                self.enqueue(lambda: self.confirm_sequence(proposal, checks, summary))
            except ValueError as error:
                self.enqueue(lambda text=str(error): self.preflight_failed(text))
            except Exception:
                self.enqueue(lambda: self.preflight_failed())
        threading.Thread(target=preflight, daemon=True).start()

    def confirm_sequence(self, proposal, checks, summary):
        self.busy = False
        if self.closing:
            return
        try:
            validate_approval(proposal, self.inventory())
        except ValueError as error:
            self.preflight_failed(str(error))
            return
        synthetic=getattr(getattr(self,'options',None),'synthetic',False)
        effect='\n\nRun these exact simulated targets? Only in-memory values change; no detector or DAQ connection exists.' if synthetic else (
            '\n\nStart the exact HV targets shown in the preview?\n'
            'Ramping during Running is allowed. HV changes can change the data recorded in this run.\n'
            'Stop retains completed/last programmed settings; no automatic rollback.')
        if proposal.direction=='reset_trip':
            effect='\n\nExecute the exact trip-reset targets in the preview? For each channel: DAC zero, wait 3 seconds, reset, verify clear. No ramp back up. Stop/error cancels remaining resets; completed actions cannot be undone.'
        if not messagebox.askokcancel('Execute simulation' if synthetic else 'HV hardware action',
            ('[SYNTHETIC — memory only, no hardware]\n' if synthetic else '[AFFECTS LV/HV OR DETECTOR HARDWARE]\n[AFFECTS DAQ OR DATA TAKING]\n')
            + summary + effect, parent=self):
            self.execute.configure(state='normal')
            self.status.configure(text='HV execution cancelled; no command sent.')
            return
        self.begin_sequence(proposal, checks)

    def preflight_failed(self, reason='OTS context unavailable. No command sent; request a fresh preview.'):
        self.busy = False
        self.pending = None
        self.status.configure(text=reason)

    def audit(self, event, **data):
        entry = {'time':datetime.datetime.now(datetime.timezone.utc).isoformat(), 'event':event, **data}
        synthetic=getattr(getattr(self,'options',None),'synthetic',False)
        path=Path(self.options.synthetic_dir)/'synthetic-audit.jsonl' if synthetic else Path(__file__).with_name('assistant-audit.jsonl')
        if synthetic:entry['synthetic']=True
        with path.open('a') as output:
            output.write(json.dumps(entry)+'\n')

    def begin_sequence(self, proposal, checks):
        self.busy = False
        if self.closing:
            return
        try:
            validate_approval(proposal, self.inventory())
            if not self.app.lv_actions.lock.acquire(blocking=False):
                raise ValueError('LV action is busy')
        except ValueError as error:
            self.pending = None
            self.status.configure(text=str(error))
            return
        try:
            self.audit('approved', proposal=proposal.public(), ots=checks)
        except OSError:
            self.app.lv_actions.lock.release()
            self.pending = None
            self.status.configure(text='Cannot write operation audit; no hardware command sent.')
            return
        self.sequence_active = True
        self.stop_requested = False
        self.current_proposal = proposal
        self.targets = list(proposal.targets)
        self.pending = None  # one-use approval, consumed before any operation
        self.stop_button.configure(state='normal')
        self.send_button.configure(state='disabled')
        for row in self.app.hv_rows:
            row.assistant_reserved = True
            row.ramp_button.configure(state='disabled')
            row.down_button.configure(state='disabled')
            for dot in row.dots.dots:
                dot.controls_enabled = False
        self.next_target()

    def next_target(self):
        if self.stop_requested or self.closing or not self.targets:
            self.end_sequence('Stopped; completed/last programmed settings retained.' if self.stop_requested or self.closing else 'Sequence complete. Check the display/readbacks for physical state.')
            return
        target = self.targets.pop(0)
        row = next(r for r in self.app.hv_rows if r.subconfig['host'] == target.host)
        self.active_row = row
        self.status.configure(text='HV %s: %s ch %s → %g V' % (self.current_proposal.direction,target.host,target.channels,target.voltage))
        # This is the sole hardware entry point in the assistant. It reuses the
        # existing calibrated HVOperation, PSU advisory lock and cancellation.
        if self.current_proposal.direction=='reset_trip':
            self.status.configure(text='Trip reset: %s ch %s · DAC zero → 3 seconds → reset'%(target.host,target.channels))
            operation=row.start_captured_trip_reset(target.channels)
        else:
            operation = row.start_captured_operation(target.channels, target.voltage,
                                                     self.current_proposal.direction == 'down')
        if operation is None:
            self.end_sequence('Could not start %s; remaining targets cancelled.' % target.host)
            return
        self.app.after(100, lambda: self.watch_target(row, operation))

    def watch_target(self, row, operation):
        if row.operation is not None:
            self.app.after(100, lambda: self.watch_target(row, operation))
            return
        result = row.status.cget('text')
        try:
            self.audit('result', host=operation.host, channels=operation.channels, result=result)
        except OSError:
            self.stop_requested = True
        self.active_row = None
        if result != 'Complete':
            self.end_sequence('%s: %s. Remaining targets cancelled; verify physical state.' % (operation.host,result))
        else:
            self.app.after(100, self.next_target)

    def end_sequence(self, text):
        for row in self.app.hv_rows:
            row.assistant_reserved = False
            state = 'normal' if row.hv_defaults_valid and not row.closing else 'disabled'
            row.ramp_button.configure(state=state)
            row.down_button.configure(state=state)
            for dot in row.dots.dots:
                dot.controls_enabled = row.hv_defaults_valid and not row.closing
        self.sequence_active = False
        self.targets = []
        self.active_row = None
        self.app.lv_actions.lock.release()
        self.stop_button.configure(state='disabled')
        self.send_button.configure(state='normal')
        self.status.configure(text=text)
        self.append('Operation', text)
        if self.conversation:
            self.conversation.history.append({'role':'user','content':'Application execution result (not physical readback): '+text})

    def stop(self):
        self.stop_requested = True
        self.targets = []
        if self.active_row is not None:
            self.active_row.cancel_operation()
        self.status.configure(text='Stopping; waiting for in-flight IO and workers. Completed settings retained.')

    def shutdown(self):
        self.closing = True
        self.pending = None
        self.cancel_project_dialog()
        if self.conversation is not None and hasattr(self.conversation,'close'):
            self.conversation.close()
        if self.sequence_active:
            self.stop()
