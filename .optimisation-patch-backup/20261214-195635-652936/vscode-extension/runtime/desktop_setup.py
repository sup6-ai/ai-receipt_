"""One-time graphical setup and frozen runtime entry point. Windows first."""
import sys,os,shutil,subprocess,threading,queue,json,webbrowser
from contextlib import contextmanager
from pathlib import Path
from client import HOME,CONFIG,load,save,request,validate_url
from desktop_defaults import SERVER
from desktop_enrol import enrol,friendly
from desktop_config import configure,disconnect,rollback,start_helper,helper_health
from portable_platforms import detected,PLATFORMS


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
    if source==target.resolve():return False
    target.parent.mkdir(parents=True,exist_ok=True)
    if CONFIG.exists():
        cfg=load()
        if cfg.get('portable_active') and target.exists():
            # Never overwrite a live runtime. Open installed setup; disconnect before upgrading.
            subprocess.Popen([str(target)],env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1'));return True
    shutil.copy2(source,target)
    # Stable, per-user Start menu launcher. No administrator rights required.
    if sys.platform=='win32':
        from portable_platforms import atomic
        shortcut=Path(os.environ['APPDATA'])/'Microsoft/Windows/Start Menu/Programs/AI Receipt Setup.cmd'
        if not any(c in str(target) for c in '%!&|<>^\r\n'):
            atomic(shortcut,('@echo off\r\nstart "" "'+str(target)+'"\r\n').encode())
    subprocess.Popen([str(target)],env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1'));return True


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
    root=tk.Tk();root.title('AI Receipt Setup');root.geometry(f'{min(740,root.winfo_screenwidth()-60)}x{min(820,root.winfo_screenheight()-100)}');root.minsize(560,460)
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
        render()
    def begin(url):
        if CONFIG.exists() and not read():return messagebox.showerror('AI Receipt','Existing credential could not be opened. Use the previous account or remove its configuration after revoking it.',parent=root)
        try:url=validate_url(url.strip())
        except ValueError as exc:return messagebox.showerror('AI Receipt',str(exc),parent=root)
        clear();cancel.clear();state['link']=None;state['phase']='auth';status.set('Opening secure browser approval…')
        ttk.Label(body,text='Sign in to your AI Receipt account and approve this device. No pairing code or terminal needed.',wraplength=600).pack(anchor='w')
        button('Open approval page again',lambda:webbrowser.open(state['link']) if state['link'] else None).pack(side='left')
        button('Cancel',cancel.set).pack(side='right')
        work(lambda:enrol(url,webbrowser.open,lambda code,link:events.put(('auth',code,link)),cancel),signed)
    def connect_tools(cfg):
        clear();state['phase']='tools';status.set(f"Signed in as {cfg['user']['name']} · {cfg['user'].get('organisation','')}. Choose installed tools to connect.")
        choices={};found=detected()
        for key,item in found.items():
            v=tk.BooleanVar(value=item['detected']);choices[key]=v
            row=ttk.Frame(body);row.pack(fill='x',pady=(3,0));ttk.Checkbutton(row,text=item['label']+(' — detected' if item['detected'] else ' — not detected'),variable=v).pack(anchor='w');ttk.Label(row,text=item['description'],wraplength=620).pack(anchor='w',padx=24)
        ttk.Label(body,text='Copilot workspace (optional; required for prompt optimisations)',font=('Segoe UI',10,'bold')).pack(anchor='w',pady=(9,2))
        workspace=tk.StringVar();wrow=ttk.Frame(body);wrow.pack(fill='x');ttk.Entry(wrow,textvariable=workspace).pack(side='left',fill='x',expand=True);ttk.Button(wrow,text='Browse',command=lambda:workspace.set(filedialog.askdirectory(parent=root) or workspace.get())).pack(side='right',padx=(8,0))
        mode=tk.StringVar(value='observe');mrow=ttk.Frame(body);mrow.pack(fill='x',pady=4);ttk.Label(mrow,text='Copilot harness:').pack(side='left');ttk.Combobox(mrow,textvariable=mode,values=['observe','legacy','transform'],state='readonly',width=12).pack(side='left',padx=8);ttk.Label(mrow,text='Choose legacy only for the Local harness.').pack(side='left')
        cache=tk.BooleanVar(value=True);repo=tk.BooleanVar();routing=tk.BooleanVar();compression=tk.BooleanVar();matching=tk.BooleanVar(value=True);auto_share=tk.BooleanVar(value=True);advice=tk.BooleanVar();autostart=tk.BooleanVar(value=sys.platform=='win32')
        for text,var in [('Allow encrypted private caching of completed standalone answers (Windows Local harness)',cache),('Allow local Git workspace indexing',repo),('Allow non-sensitive routing text to the AI Receipt backend',routing),('Allow prompt text to AI Receipt server for compression (temporary processing)',compression),('Allow organisation prompt matching and temporary server-side semantic processing',matching),('Automatically share eligible standalone answers with my authorised team for seven days',auto_share),('Allow Claude / Gemini prompt review hooks',advice),('Start the background telemetry helper at Windows sign-in',autostart)]:ttk.Checkbutton(body,text=text,variable=var).pack(anchor='w',pady=1)
        def apply():
            selected=[k for k,v in choices.items() if v.get()]
            if not selected:return messagebox.showwarning('AI Receipt','Select at least one AI tool.',parent=root)
            if 'vscode' in selected and not workspace.get() and (cache.get() or repo.get() or routing.get() or compression.get() or matching.get()):return messagebox.showwarning('AI Receipt','Select a trusted workspace to enable these Copilot optimisations.',parent=root)
            if not messagebox.askokcancel('Review changes','AI Receipt will configure telemetry and read usage metadata for selected tools. Existing settings will be backed up; JSON comments may only remain in backups. If a trusted workspace was selected, AI Receipt will install or replace only its own hook file. Restart affected tools after setup. Continue?',parent=root):return
            args=(cfg,selected,workspace.get(),mode.get(),cache.get(),repo.get(),routing.get(),advice.get(),autostart.get(),compression.get(),matching.get(),auto_share.get())
            clear();state['phase']='configure';status.set('Configuring selected AI tools…');work(lambda:configure(*args),lambda result:render())
        button('Disconnect account',lambda:do_disconnect(cfg)).pack(side='left');button('Connect selected applications',apply,True).pack(side='right')
    def do_disconnect(cfg):
        if state['busy']:return
        if not messagebox.askyesno('Disconnect','Stop collection, restore AI Receipt settings where safe and revoke this device?',parent=root):return
        clear();state['phase']='configure';status.set('Disconnecting…')
        def done(result):
            unresolved,revoked=result;render()
            if unresolved:messagebox.showwarning('Review backups','Some settings were changed after setup. Existing edits were preserved. Review the backups before reconnecting.',parent=root)
            if not revoked:messagebox.showwarning('Revoke in dashboard','Local collection stopped. Server revocation could not be confirmed; revoke the device in the dashboard.',parent=root)
        work(lambda:disconnect(cfg),done)
    def verify(cfg):
        if state['busy']:return
        status.set('Checking device authorisation and local helper…')
        def check():
            request('/api/me',config=cfg,timeout=8);return helper_health(cfg)
        work(check,lambda ok:status.set('Device authorised. '+('Helper running. Send a real AI prompt and verify its receipt.' if ok else 'Helper not running. Click Start helper.')))
    def render():
        clear();state['phase']='idle';cfg=read();state['cfg']=cfg
        if cfg and cfg.get('portable_pending'):
            status.set('Previous setup was interrupted. Restore its changes before retrying.')
            button('Recover setup',lambda:work(lambda:rollback(cfg),lambda _:render()),True).pack(side='right');return
        if cfg and cfg.get('portable_active'):
            status.set('AI Receipt setup exists for '+cfg.get('user',{}).get('name','this device')+'. Authorisation and live usage are checked separately.')
            ttk.Label(body,text='Configured tools: '+', '.join(PLATFORMS.get(k,(k,''))[0] for k in cfg.get('portable_selected',[])),wraplength=600).pack(anchor='w');ttk.Label(body,text='Restart your configured AI tools normally. No Python launcher or extension is required for the new setup.',wraplength=600).pack(anchor='w',pady=10)
            compression=tk.BooleanVar(value=bool(cfg.get('compression_consent')))
            def change_compression():
                # This is explicit consent and can be revoked without disconnecting.
                current=load();current['compression_consent']=bool(compression.get());save(current)
                status.set('Server compression '+('enabled' if compression.get() else 'disabled')+'. Changes apply to the next prompt.')
            ttk.Checkbutton(body,text='Allow prompt text to AI Receipt server for compression (temporary processing)',variable=compression,command=change_compression).pack(anchor='w',pady=4)
            cache=tk.BooleanVar(value=bool(cfg.get('cache_policy_v2') and cfg.get('cache_enabled')))
            def change_cache():
                current=load();current['cache_policy_v2']=current['cache_enabled']=current['auto_cache']=bool(cache.get());
                if not cache.get():current['auto_share_answers']=False
                save(current)
                status.set('Private encrypted answer caching '+('enabled for supported Local harness' if cache.get() else 'disabled')+'.')
            ttk.Checkbutton(body,text='Allow encrypted private caching of completed standalone answers (Windows Local harness)',variable=cache,command=change_cache).pack(anchor='w',pady=4)
            matching=tk.BooleanVar(value=bool(cfg.get('matching_consent')))
            def change_matching():
                current=load();current['matching_consent']=bool(matching.get());
                if not matching.get():current['auto_share_answers']=False
                save(current)
                status.set('Prompt matching '+('sharing enabled' if matching.get() else 'sharing disabled for future prompts')+'.')
            ttk.Checkbutton(body,text='Allow organisation matching and temporary server-side semantic processing',variable=matching,command=change_matching).pack(anchor='w',pady=4)
            sharing=tk.BooleanVar(value=bool(cfg.get('auto_share_answers')))
            def change_sharing():
                current=load()
                if sharing.get() and not (current.get('cache_enabled') and current.get('matching_consent')):
                    sharing.set(False)
                    return messagebox.showwarning('AI Receipt','Enable caching and organisation matching first.',parent=root)
                current['auto_share_answers']=bool(sharing.get());current['answer_policy_v3']=True;save(current)
                status.set('Automatic eligible team answer sharing '+('enabled' if sharing.get() else 'disabled')+'.')
            ttk.Checkbutton(body,text='Automatically share eligible standalone answers with my authorised team for seven days',variable=sharing,command=change_sharing).pack(anchor='w',pady=4)
            def clear_matching():
                if not messagebox.askyesno('Delete match history','Delete this member’s matching fingerprints and embeddings from the server? Existing receipts are retained.',parent=root):return
                work(lambda:request('/api/matching/history',config=load(),method='DELETE'),lambda result:status.set('Matching history deleted.'))
            button('Delete my match history',clear_matching).pack(anchor='w',pady=4)
            button('Disconnect',lambda:do_disconnect(cfg)).pack(side='left');button('Check connection',lambda:verify(cfg)).pack(side='right');button('Start helper',lambda:work(lambda:start_helper(cfg,cfg.get('portable_autostart',False)),lambda _:status.set('Local helper started. Verify receipts.'))).pack(side='right',padx=6);return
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
        status.set('Sign in once to securely connect this computer.')
        server=tk.StringVar(value=(cfg or {}).get('url',SERVER));ttk.Label(body,text='AI Receipt dashboard address').pack(anchor='w');ttk.Entry(body,textvariable=server).pack(fill='x',pady=(2,12));ttk.Label(body,text='Your browser will open automatically. Approve the connection, then choose your tools.',wraplength=620).pack(anchor='w')
        button('Connect',lambda:begin(server.get()),True).pack(side='right')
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
    root.protocol('WM_DELETE_WINDOW',close);render();root.after(120,poll);root.after(500,watch);root.mainloop()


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
