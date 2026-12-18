"""One-time graphical setup and frozen runtime entry point. Windows first."""
import sys,os,shutil,subprocess,threading,queue,json,webbrowser
from contextlib import contextmanager
from pathlib import Path
from client import HOME,CONFIG,load,save,request,validate_url
from desktop_defaults import SERVER
from desktop_service import ensure_local, requested_action, matches_device
from desktop_enrol import enrol,friendly
from desktop_config import configure,disconnect,rollback,start_helper,helper_health
from portable_platforms import detected,PLATFORMS,REVIEW_EVENTS


def dispatch(script,args):
    if script=='portable_worker.py':
        from portable_worker import run
        run();return
    if script=='hook.py':
        from hook import main
        try:
            cfg=None
            if len(args)>1 and args[1] in ('legacy','modern'):
                cfg=load();cfg['legacy']=args[1]=='legacy'
            result=main(args[0],json.load(sys.stdin),cfg)
        except Exception as e:
            print('AI Receipt hook failed: '+type(e).__name__,file=sys.stderr);result={}
        print(json.dumps(result));return
    if script=='native_advice.py':
        from native_advice import run
        try:result=run(args[0],json.load(sys.stdin))
        except Exception:result={}
        print(json.dumps(result));return
    raise ValueError('Unknown runtime command')


def install_executable():
    if not getattr(sys,'frozen',False):return False
    target=HOME/'desktop-app'/'AIReceipt.exe';source=Path(sys.executable).resolve()
    if source==target.resolve():
        register_protocol(target)
        return False
    target.parent.mkdir(parents=True,exist_ok=True)
    if CONFIG.exists():
        cfg=load()
        if cfg.get('portable_active') and target.exists():
            # Never overwrite a live runtime. Open installed setup; disconnect before upgrading.
            subprocess.Popen([str(target), *sys.argv[1:]],env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1'));return True
    shutil.copy2(source,target)
    register_protocol(target)
    # Stable, per-user Start menu launcher. No administrator rights required.
    if sys.platform=='win32':
        from portable_platforms import atomic
        shortcut=Path(os.environ['APPDATA'])/'Microsoft/Windows/Start Menu/Programs/AI Receipt Setup.cmd'
        if not any(c in str(target) for c in '%!&|<>^\r\n'):
            atomic(shortcut,('@echo off\r\nstart "" "'+str(target)+'"\r\n').encode())
    subprocess.Popen([str(target), *sys.argv[1:]],env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1'));return True


def register_protocol(target):
    if sys.platform != 'win32':return
    import winreg
    key = r"Software\Classes\aireceipt"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as handle:
        winreg.SetValueEx(handle, '', 0, winreg.REG_SZ, 'URL:AI Receipt')
        winreg.SetValueEx(handle, 'URL Protocol', 0, winreg.REG_SZ, '')
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key + r"\shell\open\command") as handle:
        winreg.SetValueEx(handle, '', 0, winreg.REG_SZ, f'"{target}" "%1"')


def hide_own_console():
    if sys.platform!='win32':return
    try:
        import ctypes as c
        k=c.windll.kernel32;k.GetConsoleWindow.restype=c.c_void_p
        pids=(c.c_ulong*2)();n=k.GetConsoleProcessList(pids,2)
        if n==1:c.windll.user32.ShowWindow(c.c_void_p(k.GetConsoleWindow()),0)
    except Exception:pass


def gui():
    import tkinter as tk
    from tkinter import ttk,messagebox,filedialog
    hide_own_console()
    action, server_origin, device = requested_action(sys.argv[1:], SERVER)
    if not sys.argv[1:] and (HOME / "dashboard.txt").is_file():
        server_origin = validate_url((HOME / "dashboard.txt").read_text(encoding="utf-8"))
    root=tk.Tk();root.title('AI Receipt');root.geometry(f'{min(740,root.winfo_screenwidth()-60)}x{min(600,root.winfo_screenheight()-100)}');root.minsize(560,460)
    style=ttk.Style(root);style.configure('Title.TLabel',font=('Segoe UI',18,'bold'));style.configure('Accent.TButton',font=('Segoe UI',11,'bold'))
    frame=ttk.Frame(root,padding=20);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='AI Receipt',style='Title.TLabel').pack(anchor='w');ttk.Label(frame,text='Connect once. Keep using your AI tools normally.').pack(anchor='w',pady=(0,12))
    status=tk.StringVar(value='');message=ttk.Label(frame,textvariable=status,wraplength=640,justify='left');message.pack(anchor='w',fill='x',pady=(0,12))
    footer=ttk.Frame(frame);footer.pack(side='bottom',fill='x',pady=(10,0))
    content=ttk.Frame(frame);content.pack(fill='both',expand=True)
    canvas=tk.Canvas(content,highlightthickness=0,borderwidth=0);bar=ttk.Scrollbar(content,orient='vertical',command=canvas.yview);canvas.configure(yscrollcommand=bar.set);bar.pack(side='right',fill='y');canvas.pack(side='left',fill='both',expand=True)
    body=ttk.Frame(canvas);window=canvas.create_window((0,0),window=body,anchor='nw')
    body.bind('<Configure>',lambda _:canvas.configure(scrollregion=canvas.bbox('all')));canvas.bind('<Configure>',lambda e:canvas.itemconfigure(window,width=e.width))
    def wheel(e):canvas.yview_scroll(-1 if e.delta>0 else 1,'units')
    root.bind('<MouseWheel>',wheel)
    events=queue.Queue();cancel=threading.Event();state={'busy':False,'cfg':None,'link':None,'phase':'idle'}
    def clear():
        for w in (*body.winfo_children(),*footer.winfo_children()):w.destroy()
        canvas.yview_moveto(0)
    def button(text,action,primary=False):return ttk.Button(footer,text=text,command=action,style='Accent.TButton' if primary else 'TButton')
    def work(fn,success):
        if state['busy']:return
        state['busy']=True
        def task():
            try:events.put(('done',success,fn()))
            except Exception as exc:events.put(('error',friendly(exc)))
        threading.Thread(target=task,daemon=True).start()
    def error(msg):
        state['busy']=False;messagebox.showerror('AI Receipt',msg,parent=root);render();status.set(msg)
    def poll():
        try:
            while True:
                e=events.get_nowait()
                if e[0]=='auth':state['link']=e[2];status.set('Approve in your browser. Check that the displayed value matches: '+e[1])
                elif e[0]=='error':error(e[1])
                elif e[0]=='done':
                    state['busy']=False
                    try:e[1](e[2])
                    except Exception as exc:error(friendly(exc))
        except queue.Empty:pass
        root.after(120,poll)
    def read():
        try:return load() if CONFIG.exists() else None
        except Exception as e:status.set(f'Existing device configuration could not be read: {type(e).__name__}.');return None
    def signed(cfg):
        # Preserve old manual config until a new token is successfully issued.
        old=read();cfg['desktop_authorized']=True;save(cfg);state['cfg']=cfg
        if old and not old.get('relay_key') and old.get('url')==cfg['url'] and old.get('user',{}).get('id')==cfg['user']['id'] and old.get('token')!=cfg['token']:
            # Best effort: previous manual device token is no longer used.
            def revoke_old():
                try:request('/api/logout',{},old,timeout=5)
                except Exception:pass
            threading.Thread(target=revoke_old,daemon=True).start()
        from portable_platforms import atomic
        atomic(HOME / "dashboard.txt", cfg["url"].encode())
        options = state.pop('options', None)
        if options:
            activate(cfg, options)
        else:
            render()
    def activate(cfg, options):
        clear()
        state['phase'] = 'configure'
        status.set('Connecting your AI tools…')
        work(lambda: configure(cfg, *options), lambda result: render())
    def begin(url):
        if CONFIG.exists() and not read():return messagebox.showerror('AI Receipt','Existing credential could not be opened. Use the previous account or remove its configuration after revoking it.',parent=root)
        try:url=validate_url(url.strip())
        except ValueError as exc:return messagebox.showerror('AI Receipt',str(exc),parent=root)
        clear();cancel.clear();state['link']=None;state['phase']='auth';status.set('Opening secure browser approval…')
        ttk.Label(body,text='Sign in to your AI Receipt account and approve this device. No pairing code or terminal needed.',wraplength=600).pack(anchor='w')
        button('Open approval page again',lambda:webbrowser.open(state['link']) if state['link'] else None).pack(side='left')
        button('Cancel',cancel.set).pack(side='right')
        def authorise():
            ensure_local(url)
            if cancel.is_set():
                raise ValueError('Connection cancelled.')
            return enrol(url, webbrowser.open, lambda code, link: events.put(('auth',code,link)), cancel)
        work(authorise, signed)
    def connect_tools(cfg):
        clear()
        state['phase'] = 'tools'
        server = tk.StringVar(value=cfg['url'] if cfg else server_origin)
        status.set("Choose your AI tools. Restart the selected apps after connecting.")
        ttk.Label(body, text="Dashboard address").pack(anchor="w")
        ttk.Entry(body, textvariable=server, state="readonly" if cfg else "normal").pack(fill="x", pady=(2,12))
        if cfg:
            ttk.Label(body, text="Signed in as " + cfg["user"].get("email", cfg["user"].get("name", "Unknown account"))).pack(anchor="w")
        choices={};reviews={};found=detected()
        for key,item in found.items():
            v=tk.BooleanVar(value=item['detected']);choices[key]=v
            row = ttk.Frame(body)
            row.pack(fill='x', pady=(3, 0))
            label = item['label'] + (' - detected' if item['detected'] else ' - not detected')
            ttk.Checkbutton(row, text=label, variable=v).pack(side='left')
            if key in REVIEW_EVENTS:
                reviews[key] = tk.BooleanVar()
                review = ttk.Checkbutton(row, text='Review prompts', variable=reviews[key])
                review.pack(side='right')
                def sync(*_, selected=v, control=review):
                    control.configure(state='normal' if selected.get() else 'disabled')
                v.trace_add('write', sync)
                sync()
            ttk.Label(row, text=item['description'], wraplength=380).pack(side='left', padx=8)
        advanced = ttk.Frame(body)
        show_options = tk.BooleanVar()
        def toggle_options():
            if show_options.get():
                advanced.pack(fill="x")
            else:
                advanced.pack_forget()
        ttk.Checkbutton(body,text="Optimisation and privacy settings",variable=show_options,
                        command=toggle_options).pack(anchor="w",pady=8)
        ttk.Label(body,text="Connect backs up changed settings and starts usage collection. You can disconnect at any time.",wraplength=620).pack(anchor="w")
        ttk.Label(advanced,text='Copilot workspace (optional; required for prompt optimisations)',font=('Segoe UI',10,'bold')).pack(anchor='w',pady=(9,2))
        workspace=tk.StringVar();wrow=ttk.Frame(advanced);wrow.pack(fill='x');ttk.Entry(wrow,textvariable=workspace).pack(side='left',fill='x',expand=True);ttk.Button(wrow,text='Browse',command=lambda:workspace.set(filedialog.askdirectory(parent=root) or workspace.get())).pack(side='right',padx=(8,0))
        mode=tk.StringVar(value='observe');mrow=ttk.Frame(advanced);mrow.pack(fill='x',pady=4);ttk.Label(mrow,text='Copilot harness:').pack(side='left');ttk.Combobox(mrow,textvariable=mode,values=['observe','legacy','transform'],state='readonly',width=12).pack(side='left',padx=8);ttk.Label(mrow,text='Choose legacy only for the Local harness.').pack(side='left')
        cache=tk.BooleanVar();repo=tk.BooleanVar();routing=tk.BooleanVar();compression=tk.BooleanVar();matching=tk.BooleanVar();auto_share=tk.BooleanVar();autostart=tk.BooleanVar(value=sys.platform=='win32')
        for text,var in [('Reuse private answers in supported tools. Save eligible Codex and VS Code answers privately on your AI Receipt server.',cache),('Allow local Git workspace indexing',repo),('Allow non-sensitive routing text to the AI Receipt backend',routing),('Allow prompt text to AI Receipt server for compression (temporary processing)',compression),('Allow organisation prompt matching and temporary server-side semantic processing',matching),('Automatically share eligible standalone answers with my authorised team for seven days',auto_share),('Start the background telemetry helper at Windows sign-in',autostart)]:ttk.Checkbutton(advanced,text=text,variable=var).pack(anchor='w',pady=1)
        def apply():
            if state['busy']:return
            selected=[k for k,v in choices.items() if v.get()]
            if not selected:return messagebox.showwarning('AI Receipt','Select at least one AI tool.',parent=root)
            advice = [k for k in selected if k in reviews and reviews[k].get()]
            workspace_hooks = 'vscode' in selected and bool(workspace.get())
            if 'vscode' in selected:
                selected_workspace = workspace.get().strip()

                if not selected_workspace:
                    return messagebox.showwarning(
                        'Select workspace',
                        'Choose your VS Code project folder '
                        'to enable optimisation hooks.',
                        parent=root
                    )

                if not Path(selected_workspace).is_dir():
                    return messagebox.showwarning(
                        'Invalid workspace',
                        'Choose an existing project folder.',
                        parent=root
                    )
            if cache.get() and not (workspace_hooks or advice):
                return messagebox.showwarning('Answer reuse', 'Choose a VS Code workspace or enable prompt review.', parent=root)
            if repo.get() and not (workspace_hooks or advice):
                return messagebox.showwarning('Repository indexing', 'Select a trusted workspace or enable prompt review.', parent=root)
            if auto_share.get() and not (cache.get() and matching.get() and workspace_hooks):
                return messagebox.showwarning('Sharing', 'Select VS Code, private caching and matching before enabling team sharing.', parent=root)
            if advice and not messagebox.askokcancel("Prompt review", "Enable user-wide review across projects for " + ", ".join(advice) + "? Copilot CLI suggestions are copy-only. Other tools may require manual resubmission.", parent=root):
                return
            options = (selected, workspace.get() if workspace_hooks else '', mode.get(), cache.get(), repo.get(), routing.get(),
                       advice, autostart.get(), compression.get(), matching.get(), auto_share.get())
            if cfg:
                activate(cfg, options)
            else:
                state['options'] = options
                begin(server.get())
        if cfg:
            button('Disconnect',lambda:do_disconnect(cfg)).pack(side='left')
        button('Connect',apply,True).pack(side='right')
    def do_disconnect(cfg):
        if state['busy']:return
        if not messagebox.askyesno('Disconnect','Stop collection, restore AI Receipt settings where safe and revoke this device?',parent=root):return
        clear();state['phase']='configure';status.set('Disconnecting…')
        def done(result):
            unresolved,revoked=result
            state['checked']=False
            render()
            if unresolved:messagebox.showwarning('Review backups','Some settings were changed after setup. Existing edits were preserved. Review the backups before reconnecting.',parent=root)
            if not revoked:messagebox.showwarning('Revoke in dashboard','Local collection stopped. Server revocation could not be confirmed; revoke the device in the dashboard.',parent=root)
        work(lambda:disconnect(cfg),done)
    def verify(cfg):
        if state['busy']:return
        status.set('Checking device authorisation and local helper…')
        def check():
            ensure_local(cfg["url"])
            request('/api/me',config=cfg,timeout=8)
            if not helper_health(cfg):
                start_helper(cfg, cfg.get('portable_autostart',False))
            return helper_health(cfg)
        work(check,lambda ok:status.set('Device authorised. '+('Helper running. Send a real AI prompt and verify its receipt.' if ok else 'Helper unavailable. Reopen AI Receipt to retry.')))
    def render():
        clear();state['phase']='idle';cfg=read();state['cfg']=cfg
        if cfg and cfg.get('portable_pending'):
            status.set('Previous setup was interrupted. Restore its changes before retrying.')
            button('Recover setup',lambda:work(lambda:rollback(cfg),lambda _:render()),True).pack(side='right');return
        if cfg and cfg.get('portable_active'):
            status.set('AI Receipt setup exists for '+cfg.get('user',{}).get('email',cfg.get('user',{}).get('name','this device'))+'. Authorisation and live usage are checked separately.')
            ttk.Label(body,text='Configured tools: '+', '.join(PLATFORMS.get(k,(k,''))[0] for k in cfg.get('portable_selected',[])),wraplength=600).pack(anchor='w');ttk.Label(body,text='Restart your configured AI tools normally. No Python launcher or extension is required for the new setup.',wraplength=600).pack(anchor='w',pady=10)
            reviews = cfg.get('portable_advice', [])
            if reviews:
                ttk.Label(body, text='Prompt review configured for ' + ', '.join(reviews), wraplength=600).pack(anchor='w')
            if 'codex' in reviews:
                ttk.Label(body, text='In Codex CLI, use /hooks to review and trust the AI Receipt hook before use.', wraplength=600).pack(anchor='w')
            expanded = tk.BooleanVar()
            preferences = ttk.Frame(body)
            def show_preferences():
                if expanded.get():
                    preferences.pack(fill="x")
                else:
                    preferences.pack_forget()
            ttk.Checkbutton(body,text="Optimisation and privacy settings",variable=expanded,
                            command=show_preferences).pack(anchor='w',pady=10)
            compression=tk.BooleanVar(value=bool(cfg.get('compression_consent')))
            def change_compression():
                # This is explicit consent and can be revoked without disconnecting.
                current=load();current['compression_consent']=bool(compression.get());save(current)
                status.set('Server compression '+('enabled' if compression.get() else 'disabled')+'. Changes apply to the next prompt.')
            ttk.Checkbutton(preferences,text='Allow prompt text to AI Receipt server for compression (temporary processing)',variable=compression,command=change_compression).pack(anchor='w',pady=4)
            cache=tk.BooleanVar(value=bool(cfg.get('cache_enabled')))
            def change_cache():
                current=load()
                current['private_reuse_enabled']=current['cache_enabled']=bool(cache.get())
                current['cache_policy_v2']=current['auto_cache']=bool(cache.get() and ('vscode' in current.get('portable_selected',[]) or 'codex' in current.get('portable_advice',[])))
                if not cache.get():current['auto_share_answers']=False
                save(current)
                status.set('Private answer reuse '+('enabled for supported tools' if cache.get() else 'disabled')+'.')
            ttk.Checkbutton(preferences,text='Reuse private answers in supported tools. Save eligible Codex and VS Code answers privately on your AI Receipt server.',variable=cache,command=change_cache).pack(anchor='w',pady=4)
            matching=tk.BooleanVar(value=bool(cfg.get('matching_consent')))
            def change_matching():
                current=load();current['matching_consent']=bool(matching.get());
                if not matching.get():current['auto_share_answers']=False
                save(current)
                status.set('Prompt matching '+('sharing enabled' if matching.get() else 'sharing disabled for future prompts')+'.')
            ttk.Checkbutton(preferences,text='Allow organisation matching and temporary server-side semantic processing',variable=matching,command=change_matching).pack(anchor='w',pady=4)
            sharing=tk.BooleanVar(value=bool(cfg.get('auto_share_answers')))
            def change_sharing():
                current=load()
                if sharing.get() and not (current.get('auto_cache') and current.get('matching_consent')):
                    sharing.set(False)
                    return messagebox.showwarning('AI Receipt','Enable caching and organisation matching first.',parent=root)
                current['auto_share_answers']=bool(sharing.get());current['answer_policy_v3']=True;save(current)
                status.set('Automatic eligible team answer sharing '+('enabled' if sharing.get() else 'disabled')+'.')
            ttk.Checkbutton(preferences,text='Automatically share eligible standalone answers with my authorised team for seven days',variable=sharing,command=change_sharing).pack(anchor='w',pady=4)
            def clear_matching():
                if not messagebox.askyesno('Delete match history','Delete this member’s matching fingerprints and embeddings from the server? Existing receipts are retained.',parent=root):return
                work(lambda:request('/api/matching/history',config=load(),method='DELETE'),lambda result:status.set('Matching history deleted.'))
            ttk.Button(preferences,text='Delete my match history',command=clear_matching).pack(anchor='w',pady=4)
            button('Disconnect',lambda:do_disconnect(cfg),True).pack(side='right')
            ttk.Button(body,text="Open dashboard",command=lambda:webbrowser.open(cfg["url"])).pack(anchor="w")
            if not state.get('checked'):
                state['checked'] = True
                verify(cfg)
            return
        if cfg and cfg.get('portable_settings'):
            status.set('Some backed-up settings need manual review. Existing edits were not overwritten.')
            for rec in cfg['portable_settings']:ttk.Label(body,text=str(rec.get('path'))+'\nBackup: '+str(rec.get('backup')),wraplength=640).pack(anchor='w',pady=3)
            def reviewed():
                if messagebox.askyesno('Confirm review','Have you manually restored or reviewed these settings? This clears only the recovery records.',parent=root):CONFIG.unlink(missing_ok=True);render()
            button('I have reviewed settings',reviewed).pack(side='right');return
        if cfg and cfg.get('relay_key'):
            status.set('An older extension connection is still configured. Disconnect and disable the optional AI Receipt extension in VS Code first, then reopen setup.');return
        # A freshly authorised or previously paired account may resume without requesting a new ticket.
        if cfg and cfg.get('desktop_authorized'):
            connect_tools(cfg);return
        state['checked'] = False
        connect_tools(None)
    def close():
        if state['busy']:
            if state['phase']=='auth':cancel.set();status.set('Cancelling connection…')
            else:messagebox.showinfo('AI Receipt','Configuration is running. Close the window when it finishes.',parent=root)
        else:root.destroy()
    def watch():
        cfg=state.get("cfg")
        if not state["busy"] and cfg and cfg.get("desktop_authorized") and cfg.get("token"):
            from desktop_config import revoked
            def done(expired):
                if expired and CONFIG.exists() and load().get("token")==cfg["token"]:
                    work(lambda:disconnect(cfg),lambda _:render())
            work(lambda:revoked(cfg),done)
        root.after(15000,watch)
    root.protocol('WM_DELETE_WINDOW',close)
    if action == 'disconnect':
        cfg = read()
        if not cfg or not matches_device(cfg, server_origin, device):
            messagebox.showinfo('AI Receipt', 'No matching local device to disconnect. Server access has already been revoked for the selected device if you used the dashboard.', parent=root)
            root.destroy();return
        from desktop_config import revoked
        # Only clean up after the authenticated server rejects this exact token.
        status.set('Checking server revocation…')
        def cleanup():
            if not revoked(cfg):
                raise ValueError('Server revocation not confirmed. Disconnect the device from its dashboard first.')
            return disconnect(cfg)
        def finished(result):
            unresolved, confirmed = result
            if unresolved:
                messagebox.showwarning('AI Receipt', 'Access revoked; some settings need manual review. Open setup to review backups.', parent=root)
            else:
                messagebox.showinfo('AI Receipt', 'Local integration disconnected.', parent=root)
            root.destroy()
        work(cleanup, finished)
    else:
        render()
        if sys.argv[1:] and state.get('cfg') and state['cfg'].get('url') != server_origin:
            status.set('Existing connection belongs to a different server. Disconnect it before connecting to '+server_origin+'.')
    root.after(120,poll);root.after(500,watch);root.mainloop()


@contextmanager
def setup_lock():
    HOME.mkdir(parents=True,exist_ok=True)
    with (HOME/'setup.lock').open('a+b') as f:
        f.seek(0,2)
        if f.tell()==0:f.write(b'0');f.flush()
        f.seek(0)
        try:
            if sys.platform=='win32':
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:raise ValueError('AI Receipt Setup is already open. Use the existing window.')
        yield


def main():
    if Path(sys.executable).name.lower() == 'ai-receipt-codex.exe':
        from codex_transport import main as codex_transport
        raise SystemExit(codex_transport(sys.argv[1:]))
    if len(sys.argv)>2 and sys.argv[1]=='--runtime':return dispatch(sys.argv[2],sys.argv[3:])
    if '--self-test' in sys.argv:
        import tkinter
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        print('AI Receipt runtime imports OK');return
    if install_executable():return
    with setup_lock():gui()

if __name__=='__main__':
    try:main()
    except Exception as exc:
        if len(sys.argv)>1 and sys.argv[1]=='--runtime':raise
        try:
            from tkinter import messagebox
            messagebox.showerror('AI Receipt Setup',friendly(exc))
        except Exception:print(friendly(exc),file=sys.stderr)
        sys.exit(1)
