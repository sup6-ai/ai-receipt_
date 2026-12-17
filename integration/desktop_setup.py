# ==============================================================================
# File: integration/desktop_setup.py
# What this file does in our project:
#   Serves as both the one-time Tkinter graphical setup wizard for connecting a
#   user's workstation to AI Receipt and the unified frozen-executable entry
#   point (`AIReceipt.exe --runtime ...`) that dispatches background workers
#   and IDE/CLI hooks.
# What it is responsible for:
#   1. Routing `--runtime` subcommands (`portable_worker.py`, `hook.py`,
#      `native_advice.py`) when packaged with PyInstaller.
#   2. Self-installing `AIReceipt.exe` into `~/.ai-receipt/desktop-app/` and
#      creating a per-user Windows Start Menu launcher on first launch.
#   3. Running the single-instance graphical setup UI (`gui()`), including
#      browser-based device enrolment, tool selection, consent toggles, helper
#      verification, recovery/rollback, and clean disconnection.
#   4. Enforcing a single-instance file lock (`setup_lock`) across platforms.
# ==============================================================================

"""One-time graphical setup and frozen runtime entry point. Windows first."""
# Import standard libraries: `sys`/`os` for platform, argv, and env vars; `shutil` for copying
# the frozen exe; `subprocess` for relaunching installed exe; `threading`/`queue` for non-blocking
# background UI tasks; `json` for hook stdio payloads; and `webbrowser` for browser sign-in.
import sys,os,shutil,subprocess,threading,queue,json,webbrowser
# Import `contextmanager` to implement the single-instance `setup_lock()` context manager.
from contextlib import contextmanager
# Import `Path` for clean cross-platform filesystem paths.
from pathlib import Path
# Import core client helpers: config dir (`HOME`), config file path (`CONFIG`), config read/write
# (`load`, `save`), authenticated API caller (`request`), and URL validator (`validate_url`).
from client import HOME,CONFIG,load,save,request,validate_url
# Import the default AI Receipt server URL shown in the setup UI.
from desktop_defaults import SERVER
# Import browser device-enrolment flow (`enrol`) and human-readable error formatter (`friendly`).
from desktop_enrol import enrol,friendly
# Import setup orchestration helpers to configure tools, disconnect, roll back, and manage the helper.
from desktop_config import configure,disconnect,rollback,start_helper,helper_health
# Import tool discovery (`detected`) and platform display metadata (`PLATFORMS`).
from portable_platforms import detected,PLATFORMS


# Define `dispatch(script, args)` to route `--runtime <script>` invocations inside the
# frozen `AIReceipt.exe` bundle so hooks and the background worker run without system Python.
def dispatch(script,args):
    # Dispatch into the background telemetry helper / OTLP relay worker loop.
    if script=='portable_worker.py':
        # Import the worker entry point lazily to keep GUI startup fast.
        from portable_worker import run
        # Execute the background worker loop.
        run()
        # Exit dispatch once the worker returns.
        return
    # Dispatch into the Copilot / VS Code workspace hook handler.
    if script=='hook.py':
        # Import the hook handler lazily.
        from hook import main
        # Guard hook execution so exceptions print a concise stderr notice and emit `{}`.
        try:
            # Start with no overridden config unless an explicit harness mode flag was passed.
            cfg=None
            # Support optional `legacy` or `modern` second CLI argument to force the harness mode.
            if len(args)>1 and args[1] in ('legacy','modern'):
                # Load the saved device configuration.
                cfg=load()
                # Override `legacy` mode based on the CLI argument passed by the hook file.
                cfg['legacy']=args[1]=='legacy'
            # Invoke the hook handler with the event kind (`args[0]`), stdin JSON payload, and config.
            result=main(args[0],json.load(sys.stdin),cfg)
        # Catch any hook error so the host IDE/CLI does not hang on invalid output.
        except Exception as e:
            # Log only the exception class name to stderr (never sensitive prompt text).
            print('AI Receipt hook failed: '+type(e).__name__,file=sys.stderr)
            # Fall back to an empty hook response object.
            result={}
        # Print the JSON result to stdout for the host IDE/CLI to consume.
        print(json.dumps(result))
        # Return after handling `hook.py`.
        return
    # Dispatch into the Claude/Gemini native prompt-review hook handler.
    if script=='native_advice.py':
        # Import the native advice runner lazily.
        from native_advice import run
        # Guard execution so any failure degrades cleanly to `{}`.
        try:
            # Run prompt review for the target platform (`args[0]`) using stdin JSON payload.
            result=run(args[0],json.load(sys.stdin))
        # Suppress hook errors so the host CLI can proceed cleanly.
        except Exception:
            # Fall back to an empty JSON response.
            result={}
        # Print the JSON decision object to stdout.
        print(json.dumps(result))
        # Return after handling `native_advice.py`.
        return
    # Reject any unrecognized `--runtime` target name.
    raise ValueError('Unknown runtime command')


# Define `install_executable()` to copy a freshly downloaded frozen `AIReceipt.exe` into
# `~/.ai-receipt/desktop-app/AIReceipt.exe` and relaunch from that stable location.
def install_executable():
    # Do nothing when running directly from Python source rather than a PyInstaller frozen binary.
    if not getattr(sys,'frozen',False):
        # Indicate no self-installation/relaunch occurred.
        return False
    # Define the stable target install path and resolve the currently running executable path.
    target=HOME/'desktop-app'/'AIReceipt.exe'
    # Resolve symlinks/relative segments of the currently running executable path.
    source=Path(sys.executable).resolve()
    # If we are already running from the installed target path, proceed straight to the GUI.
    if source==target.resolve():
        # Indicate we are already running from the installed binary.
        return False
    # Create the `~/.ai-receipt/desktop-app` directory if needed.
    target.parent.mkdir(parents=True,exist_ok=True)
    # Check whether an active configuration already exists before overwriting `AIReceipt.exe`.
    if CONFIG.exists():
        # Load the existing configuration to check if portable integration is currently active.
        cfg=load()
        # Avoid replacing an active binary that running hooks/helpers may still be executing.
        if cfg.get('portable_active') and target.exists():
            # Never overwrite a live runtime. Open installed setup; disconnect before upgrading.
            # Launch the already-installed binary with a clean PyInstaller environment and exit this copy.
            subprocess.Popen([str(target)],env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1'))
            # Signal that relaunch was handed off to the installed executable.
            return True
    # Copy the current executable (and timestamps/metadata) into the stable install location.
    shutil.copy2(source,target)
    # Stable, per-user Start menu launcher. No administrator rights required.
    # On Windows, create a Start Menu `.cmd` shortcut so the user can reopen Setup anytime.
    if sys.platform=='win32':
        # Import `atomic` writer to create the shortcut file safely without partial writes.
        from portable_platforms import atomic
        # Build the per-user Start Menu Programs path for `AI Receipt Setup.cmd`.
        shortcut=Path(os.environ['APPDATA'])/'Microsoft/Windows/Start Menu/Programs/AI Receipt Setup.cmd'
        # Verify the target path contains no cmd.exe metacharacters before embedding it in a batch script.
        if not any(c in str(target) for c in '%!&|<>^\r\n'):
            # Atomically write a minimal batch launcher that starts `AIReceipt.exe` detached.
            atomic(shortcut,('@echo off\r\nstart "" "'+str(target)+'"\r\n').encode())
    # Launch the newly installed executable with `PYINSTALLER_RESET_ENVIRONMENT=1` so it uses its own extraction env.
    subprocess.Popen([str(target)],env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1'))
    # Return True so the temporary download-folder instance exits immediately.
    return True


# Define `hide_own_console()` to hide the Windows console window when the GUI is launched
# standalone (without being attached to an existing terminal session).
def hide_own_console():
    # Skip console hiding on non-Windows platforms.
    if sys.platform!='win32':
        # Return immediately on macOS/Linux.
        return
    # Best-effort Win32 API call; never fail GUI startup if console APIs are unavailable.
    try:
        # Import `ctypes` locally for Win32 `kernel32` and `user32` calls.
        import ctypes as c
        # Bind `kernel32` and declare `GetConsoleWindow` return type as a pointer-sized handle.
        k=c.windll.kernel32
        # Set the return type to `c_void_p` so 64-bit HWND handles are not truncated.
        k.GetConsoleWindow.restype=c.c_void_p
        # Allocate a 2-element PID array to check how many processes share this console.
        pids=(c.c_ulong*2)()
        # Query the number of processes attached to the current console.
        n=k.GetConsoleProcessList(pids,2)
        # Hide the console (`SW_HIDE = 0`) only if this process owns it alone (not run from an existing shell).
        if n==1:
            # Call `ShowWindow(hwnd, 0)` to hide the standalone console window.
            c.windll.user32.ShowWindow(c.c_void_p(k.GetConsoleWindow()),0)
    # Ignore any ctypes/Win32 lookup error cleanly.
    except Exception:
        # Proceed with launching the GUI even if hiding the console failed.
        pass


# Define `gui()` to construct and run the Tkinter setup wizard window, managing enrolment,
# tool selection, live consent toggles, helper lifecycle, recovery, and disconnection.
def gui():
    # Import `tkinter` and themed widgets/dialogs lazily so CLI `--runtime` hooks never load Tk.
    import tkinter as tk
    # Import `ttk` for native-styled widgets, `messagebox` for prompts/alerts, and `filedialog` for folder picking.
    from tkinter import ttk,messagebox,filedialog
    # Hide the extra console window when launched by double-clicking the executable on Windows.
    hide_own_console()
    # Create the root Tkinter window.
    root=tk.Tk()
    # Set the window title shown in the title bar and taskbar.
    root.title('AI Receipt Setup')
    # Size the window comfortably within the current screen dimensions.
    root.geometry(f'{min(740,root.winfo_screenwidth()-60)}x{min(820,root.winfo_screenheight()-100)}')
    # Enforce a sensible minimum size so controls remain legible.
    root.minsize(560,460)
    # Initialize ttk styles and configure custom title label and primary accent button fonts.
    style=ttk.Style(root)
    # Style the main page heading in bold 18pt Segoe UI.
    style.configure('Title.TLabel',font=('Segoe UI',18,'bold'))
    # Style primary action buttons in bold 11pt Segoe UI.
    style.configure('Accent.TButton',font=('Segoe UI',11,'bold'))
    # Create the outer padded container frame filling the entire window.
    frame=ttk.Frame(root,padding=20)
    # Pack the outer frame to expand dynamically with window resizing.
    frame.pack(fill='both',expand=True)
    # Display the static application heading at the top left.
    ttk.Label(frame,text='AI Receipt',style='Title.TLabel').pack(anchor='w')
    # Display the short subtitle explaining the one-time setup flow.
    ttk.Label(frame,text='Connect once. Keep using your AI tools normally.').pack(anchor='w',pady=(0,12))
    # Hold the dynamic status/instruction banner text.
    status=tk.StringVar(value='')
    # Create a wrapping status label bound to `status` directly under the subtitle.
    message=ttk.Label(frame,textvariable=status,wraplength=640,justify='left')
    # Pack the status label across the top width.
    message.pack(anchor='w',fill='x',pady=(0,12))
    # Create the bottom footer bar for action buttons (kept pinned at the bottom).
    footer=ttk.Frame(frame)
    # Pack the footer along the bottom edge.
    footer.pack(side='bottom',fill='x',pady=(10,0))
    # Create the middle scrollable container frame between the status banner and footer.
    content=ttk.Frame(frame)
    # Pack `content` to occupy all remaining vertical and horizontal space.
    content.pack(fill='both',expand=True)
    # Create a borderless canvas to host the scrollable `body` frame.
    canvas=tk.Canvas(content,highlightthickness=0,borderwidth=0)
    # Create a vertical scrollbar wired to `canvas.yview`.
    bar=ttk.Scrollbar(content,orient='vertical',command=canvas.yview)
    # Connect the canvas scroll position callback back to the scrollbar.
    canvas.configure(yscrollcommand=bar.set)
    # Place the scrollbar on the right edge of `content`.
    bar.pack(side='right',fill='y')
    # Place the canvas on the left to fill the remaining area.
    canvas.pack(side='left',fill='both',expand=True)
    # Create the inner `body` frame where each screen renders its controls.
    body=ttk.Frame(canvas)
    # Embed `body` inside the canvas anchored to the top-left corner.
    window=canvas.create_window((0,0),window=body,anchor='nw')
    # Update the scrollable region whenever `body` changes size.
    body.bind('<Configure>',lambda _:canvas.configure(scrollregion=canvas.bbox('all')))
    # Keep the embedded `body` frame width synchronized with the canvas width on resize.
    canvas.bind('<Configure>',lambda e:canvas.itemconfigure(window,width=e.width))
    # Define `wheel(e)` to scroll the canvas vertically on mouse wheel events.
    def wheel(e):
        # Scroll up (-1) for positive wheel delta or down (+1) for negative delta.
        canvas.yview_scroll(-1 if e.delta>0 else 1,'units')
    # Bind mouse wheel scrolling globally on the root window.
    root.bind('<MouseWheel>',wheel)
    # Create a thread-safe event queue for background workers, a cancellation event, and UI state dict.
    events=queue.Queue()
    # Create a threading Event used to cancel an in-flight browser enrolment poll.
    cancel=threading.Event()
    # Track whether a background task is running, the current config, auth link, and UI phase.
    state={'busy':False,'cfg':None,'link':None,'phase':'idle'}
    # Define `clear()` to destroy all widgets in `body` and `footer` before rendering a new view.
    def clear():
        # Destroy every child widget in both the scrollable body and bottom footer.
        for w in (*body.winfo_children(),*footer.winfo_children()):
            # Remove the widget from Tkinter.
            w.destroy()
        # Reset the canvas scroll position back to the top.
        canvas.yview_moveto(0)
    # Define `button(text, action, primary=False)` to create a consistently styled footer/body button.
    def button(text,action,primary=False):
        # Return a `ttk.Button` using the bold accent style when `primary=True`.
        return ttk.Button(footer,text=text,command=action,style='Accent.TButton' if primary else 'TButton')
    # Define `work(fn, success)` to run blocking network/disk work in a daemon thread and queue results.
    def work(fn,success):
        # Ignore duplicate clicks while another background operation is already in flight.
        if state['busy']:
            # Prevent concurrent state mutations.
            return
        # Mark the UI as busy until the background thread posts `done` or `error`.
        state['busy']=True
        # Define the worker thread target that captures exceptions cleanly.
        def task():
            # Execute `fn()` and push either a `done` or `error` event for the UI thread `poll()` loop.
            try:
                # Queue the return value along with its UI-thread success callback.
                events.put(('done',success,fn()))
            # Convert any background exception into a user-friendly message on the queue.
            except Exception as exc:
                # Queue the formatted error string for `poll()` to display safely on the main thread.
                events.put(('error',friendly(exc)))
        # Start the worker in a daemon thread so it never blocks app shutdown.
        threading.Thread(target=task,daemon=True).start()
    # Define `error(msg)` to display a modal error dialog, refresh the view, and update the status banner.
    def error(msg):
        # Clear the busy flag before showing the error state.
        state['busy']=False
        # Show a modal error dialog parented to the setup window.
        messagebox.showerror('AI Receipt',msg,parent=root)
        # Re-render the current screen state cleanly.
        render()
        # Keep the error text visible in the top status banner after re-rendering.
        status.set(msg)
    # Define `poll()` to drain queued events from background threads on the Tkinter main thread every 120ms.
    def poll():
        # Drain all currently available queue events without blocking the UI thread.
        try:
            # Loop until `queue.Empty` is raised.
            while True:
                # Fetch the next queued event tuple non-blockingly.
                e=events.get_nowait()
                # Handle browser approval URL notification emitted during enrolment.
                if e[0]=='auth':
                    # Store the approval link so the "Open approval page again" button can reopen it.
                    state['link']=e[2]
                    # Show the verification code so the user can confirm it matches the browser prompt.
                    status.set('Approve in your browser. Check that the displayed value matches: '+e[1])
                # Handle background task errors.
                elif e[0]=='error':
                    # Display the error dialog and restore the view.
                    error(e[1])
                # Handle successful background task completion.
                elif e[0]=='done':
                    # Clear the busy flag before invoking the UI-thread callback.
                    state['busy']=False
                    # Run the success callback and surface any UI-callback exception safely.
                    try:
                        # Pass the worker's return value `e[2]` to the callback `e[1]`.
                        e[1](e[2])
                    # Show a friendly error if the UI callback itself raised an exception.
                    except Exception as exc:
                        # Format and display the callback error.
                        error(friendly(exc))
        # Stop draining once the queue is empty.
        except queue.Empty:
            # No more events right now; schedule the next poll tick below.
            pass
        # Reschedule `poll()` on the Tkinter event loop after 120 milliseconds.
        root.after(120,poll)
    # Define `read()` to safely load `CONFIG` if it exists, surfacing decryption/JSON errors in `status`.
    def read():
        # Attempt to read and decrypt/parse the local configuration file.
        try:
            # Load config when present on disk; otherwise return None.
            return load() if CONFIG.exists() else None
        # Report unreadable/corrupt credential files without crashing the GUI.
        except Exception as e:
            # Display only the exception class name in the status banner.
            status.set(f'Existing device configuration could not be read: {type(e).__name__}.')
            # Return None so the UI can handle the unreadable state safely.
            return None
    # Define `signed(cfg)` to persist a newly enrolled device token and revoke any superseded manual token.
    def signed(cfg):
        # Preserve old manual config until a new token is successfully issued.
        # Read any previous configuration before overwriting it with the newly authorized one.
        old=read()
        # Mark this configuration as desktop-authorized.
        cfg['desktop_authorized']=True
        # Persist the new configuration atomically to disk.
        save(cfg)
        # Update the in-memory UI state with the saved config.
        state['cfg']=cfg
        # If the same user on the same server previously had a different manual token, revoke the old one.
        if old and not old.get('relay_key') and old.get('url')==cfg['url'] and old.get('user',{}).get('id')==cfg['user']['id'] and old.get('token')!=cfg['token']:
            # Best effort: previous manual device token is no longer used.
            # Define a background thread task to log out the old token without blocking the UI.
            def revoke_old():
                # Send `/api/logout` using the old credentials, ignoring transient network errors.
                try:
                    # Request server-side revocation of the superseded token.
                    request('/api/logout',{},old,timeout=5)
                # Ignore failures since revocation here is best-effort cleanup.
                except Exception:
                    # Continue silently if the server is unreachable or already invalidated the token.
                    pass
            # Run old-token revocation asynchronously in a daemon thread.
            threading.Thread(target=revoke_old,daemon=True).start()
        # Transition the UI to the next screen (tool selection) now that `desktop_authorized` is True.
        render()
    # Define `begin(url)` to validate the dashboard URL and start browser-based device enrolment.
    def begin(url):
        # Refuse to overwrite an existing unreadable credential file so the user does not orphan an active device.
        if CONFIG.exists() and not read():
            # Warn the user to recover or remove the previous credential first.
            return messagebox.showerror('AI Receipt','Existing credential could not be opened. Use the previous account or remove its configuration after revoking it.',parent=root)
        # Validate and normalize the entered AI Receipt server URL.
        try:
            # Strip whitespace and enforce allowed scheme/host rules via `validate_url`.
            url=validate_url(url.strip())
        # Show the validation error message if the URL is invalid.
        except ValueError as exc:
            # Alert the user and keep them on the server URL screen.
            return messagebox.showerror('AI Receipt',str(exc),parent=root)
        # Clear current controls and switch into the waiting-for-browser-approval view.
        clear()
        # Reset any prior cancellation signal before starting a new enrolment attempt.
        cancel.clear()
        # Clear any stale approval link from a previous attempt.
        state['link']=None
        # Set phase to `'auth'` so closing the window during auth cancels cleanly.
        state['phase']='auth'
        # Update the status banner while the enrolment request initializes.
        status.set('Opening secure browser approval…')
        # Explain to the user that approval happens in their browser with no manual pairing code needed.
        ttk.Label(body,text='Sign in to your AI Receipt account and approve this device. No pairing code or terminal needed.',wraplength=600).pack(anchor='w')
        # Provide a button to reopen the browser approval URL if the user closed the tab.
        button('Open approval page again',lambda:webbrowser.open(state['link']) if state['link'] else None).pack(side='left')
        # Provide a Cancel button that sets the `cancel` event checked by `enrol()`.
        button('Cancel',cancel.set).pack(side='right')
        # Launch `enrol()` in the background thread and hand the resulting config to `signed()`.
        work(lambda:enrol(url,webbrowser.open,lambda code,link:events.put(('auth',code,link)),cancel),signed)
    # Define `connect_tools(cfg)` to render tool checkboxes, Copilot workspace/harness options, and consent toggles.
    def connect_tools(cfg):
        # Clear previous controls and show the signed-in user and organisation name.
        clear()
        # Mark UI phase as tool selection.
        state['phase']='tools'
        # Greet the signed-in user and prompt them to pick which AI tools to connect.
        status.set(f"Signed in as {cfg['user']['name']} · {cfg['user'].get('organisation','')}. Choose installed tools to connect.")
        # Track BooleanVars keyed by platform ID and detect which AI tools exist on this machine.
        choices={}
        # Probe the host for installed AI coding tools.
        found=detected()
        # Render one checkbox and description row for each supported platform.
        for key,item in found.items():
            # Pre-check tools that were automatically detected on the system.
            v=tk.BooleanVar(value=item['detected'])
            # Save the variable so `apply()` can collect all selected platform keys.
            choices[key]=v
            # Create a container frame for this tool's checkbox and description.
            row=ttk.Frame(body)
            # Pack the tool row with slight top spacing.
            row.pack(fill='x',pady=(3,0))
            # Add the tool checkbox indicating whether it was detected locally.
            ttk.Checkbutton(row,text=item['label']+(' — detected' if item['detected'] else ' — not detected'),variable=v).pack(anchor='w')
            # Add the indented explanatory description under the checkbox.
            ttk.Label(row,text=item['description'],wraplength=620).pack(anchor='w',padx=24)
        # Render the optional Copilot workspace picker header.
        ttk.Label(body,text='Copilot workspace (optional; required for prompt optimisations)',font=('Segoe UI',10,'bold')).pack(anchor='w',pady=(9,2))
        # Hold the selected trusted workspace path string.
        workspace=tk.StringVar()
        # Create a horizontal row for the workspace entry box and Browse button.
        wrow=ttk.Frame(body)
        # Pack the workspace row across the body width.
        wrow.pack(fill='x')
        # Add the text entry bound to `workspace`.
        ttk.Entry(wrow,textvariable=workspace).pack(side='left',fill='x',expand=True)
        # Add a Browse button that opens a folder chooser while preserving the prior value if cancelled.
        ttk.Button(wrow,text='Browse',command=lambda:workspace.set(filedialog.askdirectory(parent=root) or workspace.get())).pack(side='right',padx=(8,0))
        # Hold the chosen Copilot hook harness mode (defaulting to `'observe'`).
        mode=tk.StringVar(value='observe')
        # Create a horizontal row for the Copilot harness selector.
        mrow=ttk.Frame(body)
        # Pack the harness selector row.
        mrow.pack(fill='x',pady=4)
        # Label the harness combobox.
        ttk.Label(mrow,text='Copilot harness:').pack(side='left')
        # Provide read-only choices for `observe`, `legacy`, and `transform` hook modes.
        ttk.Combobox(mrow,textvariable=mode,values=['observe','legacy','transform'],state='readonly',width=12).pack(side='left',padx=8)
        # Clarify when to pick `legacy` mode.
        ttk.Label(mrow,text='Choose legacy only for the Local harness.').pack(side='left')
        # Initialize BooleanVars for all optional privacy, caching, sharing, advice, and autostart consents.
        cache=tk.BooleanVar(value=True)
        # Default Git repo indexing off until opted in.
        repo=tk.BooleanVar()
        # Default routing text telemetry off until opted in.
        routing=tk.BooleanVar()
        # Default server-side prompt compression consent off until opted in.
        compression=tk.BooleanVar()
        # Default organisation prompt matching on.
        matching=tk.BooleanVar(value=True)
        # Default 7-day automatic eligible team answer sharing on.
        auto_share=tk.BooleanVar(value=True)
        # Default Claude/Gemini prompt review hooks off until opted in.
        advice=tk.BooleanVar()
        # Default Windows sign-in helper autostart on only on Windows.
        autostart=tk.BooleanVar(value=sys.platform=='win32')
        # Render a checkbox for each consent/autostart option with clear user-facing wording.
        for text,var in [('Allow encrypted private caching of completed standalone answers (Windows Local harness)',cache),('Allow local Git workspace indexing',repo),('Allow non-sensitive routing text to the AI Receipt backend',routing),('Allow prompt text to AI Receipt server for compression (temporary processing)',compression),('Allow organisation prompt matching and temporary server-side semantic processing',matching),('Automatically share eligible standalone answers with my authorised team for seven days',auto_share),('Allow Claude / Gemini prompt review hooks',advice),('Start the background telemetry helper at Windows sign-in',autostart)]:
            # Pack each consent checkbox left-aligned inside `body`.
            ttk.Checkbutton(body,text=text,variable=var).pack(anchor='w',pady=1)
        # Define `apply()` to validate selections, confirm changes, and run `configure()` in the background.
        def apply():
            # Collect the list of checked platform identifiers.
            selected=[k for k,v in choices.items() if v.get()]
            # Require at least one AI tool to be selected before configuring.
            if not selected:
                # Warn the user to pick at least one tool.
                return messagebox.showwarning('AI Receipt','Select at least one AI tool.',parent=root)
            # If VS Code Copilot optimisations are enabled, require a chosen trusted workspace folder.
            if 'vscode' in selected and not workspace.get() and (cache.get() or repo.get() or routing.get() or compression.get() or matching.get()):
                # Prompt the user to select a workspace folder first.
                return messagebox.showwarning('AI Receipt','Select a trusted workspace to enable these Copilot optimisations.',parent=root)
            # Ask for explicit confirmation explaining backups, JSONC comment caveat, and hook installation.
            if not messagebox.askokcancel('Review changes','AI Receipt will configure telemetry and read usage metadata for selected tools. Existing settings will be backed up; JSON comments may only remain in backups. If a trusted workspace was selected, AI Receipt will install or replace only its own hook file. Restart affected tools after setup. Continue?',parent=root):
                # Abort setup if the user clicked Cancel.
                return
            # Bundle all configuration arguments in the exact signature order expected by `configure()`.
            args=(cfg,selected,workspace.get(),mode.get(),cache.get(),repo.get(),routing.get(),advice.get(),autostart.get(),compression.get(),matching.get(),auto_share.get())
            # Clear the UI and show configuration progress while the background worker runs.
            clear()
            # Mark phase as `'configure'` so accidental window closes prompt the user to wait.
            state['phase']='configure'
            # Inform the user that configuration is underway.
            status.set('Configuring selected AI tools…')
            # Run `configure(*args)` in the background and re-render the active summary screen on completion.
            work(lambda:configure(*args),lambda result:render())
        # Add a left button to disconnect/revoke the account before connecting tools.
        button('Disconnect account',lambda:do_disconnect(cfg)).pack(side='left')
        # Add the primary right button to apply the selected tool configurations.
        button('Connect selected applications',apply,True).pack(side='right')
    # Define `do_disconnect(cfg)` to confirm, stop collection, restore backed-up settings, and revoke the device.
    def do_disconnect(cfg):
        # Ignore clicks while another background task is busy.
        if state['busy']:
            # Prevent overlapping configuration/disconnection operations.
            return
        # Confirm with the user before tearing down local hooks/settings and revoking the token.
        if not messagebox.askyesno('Disconnect','Stop collection, restore AI Receipt settings where safe and revoke this device?',parent=root):
            # Cancel disconnection if the user declined.
            return
        # Clear the body/footer and show disconnection progress.
        clear()
        # Set phase to `'configure'` while restoration/revocation runs.
        state['phase']='configure'
        # Update the status banner.
        status.set('Disconnecting…')
        # Define `done(result)` to refresh the UI and warn if backups need review or server revocation failed.
        def done(result):
            # Unpack whether any edited settings could not be auto-restored and whether server revocation succeeded.
            unresolved,revoked=result
            # Re-render the main view (either review screen or fresh sign-in screen).
            render()
            # Warn the user if manual review of backed-up settings is needed to avoid overwriting their edits.
            if unresolved:
                # Show non-destructive backup warning dialog.
                messagebox.showwarning('Review backups','Some settings were changed after setup. Existing edits were preserved. Review the backups before reconnecting.',parent=root)
            # Warn the user if the server could not be reached to confirm token revocation.
            if not revoked:
                # Instruct the user to revoke the device from the web dashboard if needed.
                messagebox.showwarning('Revoke in dashboard','Local collection stopped. Server revocation could not be confirmed; revoke the device in the dashboard.',parent=root)
        # Execute `disconnect(cfg)` in the background thread.
        work(lambda:disconnect(cfg),done)
    # Define `verify(cfg)` to test server token validity (`/api/me`) and local helper health.
    def verify(cfg):
        # Ignore verification clicks while a background operation is already running.
        if state['busy']:
            # Do not queue overlapping verification requests.
            return
        # Inform the user that both device authorisation and helper health are being checked.
        status.set('Checking device authorisation and local helper…')
        # Define `check()` to run both checks sequentially in the background thread.
        def check():
            # Verify the device token with the backend `/api/me` endpoint.
            request('/api/me',config=cfg,timeout=8)
            # Check whether the local background helper process is responding cleanly.
            return helper_health(cfg)
        # Run `check()` and update the status banner with the combined result.
        work(check,lambda ok:status.set('Device authorised. '+('Helper running. Send a real AI prompt and verify its receipt.' if ok else 'Helper not running. Click Start helper.')))
    # Define `render()` to inspect the current `CONFIG` state and render the appropriate setup screen.
    def render():
        # Clear existing body/footer widgets before drawing the current state's view.
        clear()
        # Reset UI phase to `'idle'`.
        state['phase']='idle'
        # Reload configuration from disk so the UI always reflects the latest persisted state.
        cfg=read()
        # Cache the loaded config in `state` for background checks (such as `watch()`).
        state['cfg']=cfg
        # Screen 1: Recover an interrupted previous setup before letting the user proceed.
        if cfg and cfg.get('portable_pending'):
            # Explain that an earlier setup attempt did not finish cleanly.
            status.set('Previous setup was interrupted. Restore its changes before retrying.')
            # Offer a primary button to roll back partial changes and re-render.
            button('Recover setup',lambda:work(lambda:rollback(cfg),lambda _:render()),True).pack(side='right')
            # Stop rendering further screens while recovery is pending.
            return
        # Screen 2: Active setup summary, live consent controls, match-history deletion, and helper controls.
        if cfg and cfg.get('portable_active'):
            # Display who this device is configured for.
            status.set('AI Receipt setup exists for '+cfg.get('user',{}).get('name','this device')+'. Authorisation and live usage are checked separately.')
            # List the human-readable names of all configured platforms.
            ttk.Label(body,text='Configured tools: '+', '.join(PLATFORMS.get(k,(k,''))[0] for k in cfg.get('portable_selected',[])),wraplength=600).pack(anchor='w')
            # Remind the user to restart configured tools normally with no extra extension required.
            ttk.Label(body,text='Restart your configured AI tools normally. No Python launcher or extension is required for the new setup.',wraplength=600).pack(anchor='w',pady=10)
            # Initialize checkbox state for server-side prompt compression consent.
            compression=tk.BooleanVar(value=bool(cfg.get('compression_consent')))
            # Define `change_compression()` to persist compression consent toggles immediately.
            def change_compression():
                # This is explicit consent and can be revoked without disconnecting.
                # Reload current config so sibling settings are preserved.
                current=load()
                # Update the compression consent flag.
                current['compression_consent']=bool(compression.get())
                # Save updated config to disk.
                save(current)
                # Confirm the new compression state in the status banner.
                status.set('Server compression '+('enabled' if compression.get() else 'disabled')+'. Changes apply to the next prompt.')
            # Render the server compression consent checkbox.
            ttk.Checkbutton(body,text='Allow prompt text to AI Receipt server for compression (temporary processing)',variable=compression,command=change_compression).pack(anchor='w',pady=4)
            # Initialize checkbox state for encrypted local answer caching.
            cache=tk.BooleanVar(value=bool(cfg.get('cache_policy_v2') and cfg.get('cache_enabled')))
            # Define `change_cache()` to persist answer caching toggles and disable sharing if cache is turned off.
            def change_cache():
                # Reload current config before updating cache flags.
                current=load()
                # Synchronize `cache_policy_v2`, `cache_enabled`, and `auto_cache` with the checkbox.
                current['cache_policy_v2']=current['cache_enabled']=current['auto_cache']=bool(cache.get())
                # Disable automatic team answer sharing when local answer caching is turned off.
                if not cache.get():
                    # Team sharing depends on eligible standalone answer caching, so clear it too.
                    current['auto_share_answers']=False
                # Save updated config to disk.
                save(current)
                # Confirm the updated private cache state in the status banner.
                status.set('Private encrypted answer caching '+('enabled for supported Local harness' if cache.get() else 'disabled')+'.')
            # Render the private encrypted answer caching checkbox.
            ttk.Checkbutton(body,text='Allow encrypted private caching of completed standalone answers (Windows Local harness)',variable=cache,command=change_cache).pack(anchor='w',pady=4)
            # Initialize checkbox state for organisation prompt matching consent.
            matching=tk.BooleanVar(value=bool(cfg.get('matching_consent')))
            # Define `change_matching()` to persist matching consent toggles and disable team sharing if off.
            def change_matching():
                # Reload current config before modifying matching flags.
                current=load()
                # Store the updated matching consent boolean.
                current['matching_consent']=bool(matching.get())
                # Turn off automatic answer sharing if matching consent is revoked.
                if not matching.get():
                    # Team answer sharing requires matching consent, so disable it too.
                    current['auto_share_answers']=False
                # Save updated config to disk.
                save(current)
                # Confirm the updated prompt-matching state in the status banner.
                status.set('Prompt matching '+('sharing enabled' if matching.get() else 'sharing disabled for future prompts')+'.')
            # Render the organisation prompt-matching consent checkbox.
            ttk.Checkbutton(body,text='Allow organisation matching and temporary server-side semantic processing',variable=matching,command=change_matching).pack(anchor='w',pady=4)
            # Initialize checkbox state for automatic 7-day team answer sharing.
            sharing=tk.BooleanVar(value=bool(cfg.get('auto_share_answers')))
            # Define `change_sharing()` to enforce prerequisites (caching + matching) before enabling sharing.
            def change_sharing():
                # Reload current config to verify up-to-date prerequisite flags.
                current=load()
                # Require both caching and organisation matching to be enabled before enabling team sharing.
                if sharing.get() and not (current.get('cache_enabled') and current.get('matching_consent')):
                    # Revert the checkbox UI back to unchecked.
                    sharing.set(False)
                    # Explain to the user which prerequisites must be enabled first.
                    return messagebox.showwarning('AI Receipt','Enable caching and organisation matching first.',parent=root)
                # Save the automatic team sharing setting and mark answer policy v3 active.
                current['auto_share_answers']=bool(sharing.get())
                # Record that the user opted into the v3 answer-sharing policy semantics.
                current['answer_policy_v3']=True
                # Persist the updated configuration.
                save(current)
                # Confirm the updated sharing setting in the status banner.
                status.set('Automatic eligible team answer sharing '+('enabled' if sharing.get() else 'disabled')+'.')
            # Render the automatic team answer sharing checkbox.
            ttk.Checkbutton(body,text='Automatically share eligible standalone answers with my authorised team for seven days',variable=sharing,command=change_sharing).pack(anchor='w',pady=4)
            # Define `clear_matching()` to delete this user's server-side matching fingerprints and embeddings.
            def clear_matching():
                # Ask for explicit confirmation before issuing the destructive DELETE request.
                if not messagebox.askyesno('Delete match history','Delete this member’s matching fingerprints and embeddings from the server? Existing receipts are retained.',parent=root):
                    # Abort if the user cancelled.
                    return
                # Call `DELETE /api/matching/history` in the background and confirm completion in `status`.
                work(lambda:request('/api/matching/history',config=load(),method='DELETE'),lambda result:status.set('Matching history deleted.'))
            # Render the button allowing the user to delete their server-side match history.
            button('Delete my match history',clear_matching).pack(anchor='w',pady=4)
            # Add the footer Disconnect button.
            button('Disconnect',lambda:do_disconnect(cfg)).pack(side='left')
            # Add the footer Check connection button.
            button('Check connection',lambda:verify(cfg)).pack(side='right')
            # Add the footer Start helper button to launch/restart the background helper on demand.
            button('Start helper',lambda:work(lambda:start_helper(cfg,cfg.get('portable_autostart',False)),lambda _:status.set('Local helper started. Verify receipts.'))).pack(side='right',padx=6)
            # Stop here since the active configuration screen is fully rendered.
            return
        # Screen 3: Manual backup review state after a partial disconnect preserved user edits.
        if cfg and cfg.get('portable_settings'):
            # Explain why manual inspection of backed-up files is requested.
            status.set('Some backed-up settings need manual review. Existing edits were not overwritten.')
            # List each affected config file path and its corresponding backup file path.
            for rec in cfg['portable_settings']:
                # Display the target and backup paths in a wrapping label.
                ttk.Label(body,text=str(rec.get('path'))+'\nBackup: '+str(rec.get('backup')),wraplength=640).pack(anchor='w',pady=3)
            # Define `reviewed()` to clear recovery records once the user confirms manual review.
            def reviewed():
                # Confirm the user actually reviewed/restored the listed backups before unlinking `CONFIG`.
                if messagebox.askyesno('Confirm review','Have you manually restored or reviewed these settings? This clears only the recovery records.',parent=root):
                    # Remove `CONFIG` so setup returns to a clean state.
                    CONFIG.unlink(missing_ok=True)
                    # Re-render the initial sign-in screen.
                    render()
            # Render the confirmation button in the footer.
            button('I have reviewed settings',reviewed).pack(side='right')
            # Stop here since the backup review screen is rendered.
            return
        # Screen 4: Block setup when a legacy VS Code extension relay configuration is still present.
        if cfg and cfg.get('relay_key'):
            # Instruct the user to disconnect/disable the older extension before using portable setup.
            status.set('An older extension connection is still configured. Disconnect and disable the optional AI Receipt extension in VS Code first, then reopen setup.')
            # Stop rendering until the old extension config is cleared.
            return
        # A freshly authorised or previously paired account may resume without requesting a new ticket.
        # Screen 5: User has authorized the device but not yet connected tools — show tool picker.
        if cfg and cfg.get('desktop_authorized'):
            # Render the tool selection and consent form.
            connect_tools(cfg)
            # Stop here since `connect_tools` rendered the view.
            return
        # Screen 6: Initial unconfigured state — prompt for dashboard URL and Connect button.
        status.set('Sign in once to securely connect this computer.')
        # Pre-fill the dashboard URL from any partial config or fall back to `SERVER`.
        server=tk.StringVar(value=(cfg or {}).get('url',SERVER))
        # Label the dashboard URL input field.
        ttk.Label(body,text='AI Receipt dashboard address').pack(anchor='w')
        # Add the text entry bound to `server`.
        ttk.Entry(body,textvariable=server).pack(fill='x',pady=(2,12))
        # Explain what happens after clicking Connect.
        ttk.Label(body,text='Your browser will open automatically. Approve the connection, then choose your tools.',wraplength=620).pack(anchor='w')
        # Add the primary Connect button to initiate browser device enrolment.
        button('Connect',lambda:begin(server.get()),True).pack(side='right')
    # Define `close()` to handle window close button requests safely during busy operations.
    def close():
        # Check whether a background operation is currently running.
        if state['busy']:
            # During browser authentication, treat closing as cancelling the enrolment poll.
            if state['phase']=='auth':
                # Signal the enrolment poller to abort cleanly.
                cancel.set()
                # Inform the user that cancellation is in progress.
                status.set('Cancelling connection…')
            # Otherwise ask the user to wait until configuration/disconnection completes.
            else:
                # Show an informational prompt rather than interrupting mid-write.
                messagebox.showinfo('AI Receipt','Configuration is running. Close the window when it finishes.',parent=root)
        # When idle, destroy the Tkinter window and exit `mainloop()`.
        else:
            # Close the application window normally.
            root.destroy()
    # Define `watch()` to periodically check if the current device token was revoked on the server.
    def watch():
        # Read the latest cached configuration from UI state.
        cfg=state.get("cfg")
        # Only poll revocation when idle and holding an authorized device token.
        if not state["busy"] and cfg and cfg.get("desktop_authorized") and cfg.get("token"):
            # Import `revoked` lazily to check server-side token validity.
            from desktop_config import revoked
            # Define `done(expired)` to trigger automatic local disconnect if the token was revoked remotely.
            def done(expired):
                # Re-verify the token on disk still matches `cfg` before disconnecting to avoid races.
                if expired and CONFIG.exists() and load().get("token")==cfg["token"]:
                    # Disconnect locally and re-render the UI back to sign-in state.
                    work(lambda:disconnect(cfg),lambda _:render())
            # Check revocation status in the background thread.
            work(lambda:revoked(cfg),done)
        # Schedule the next revocation check in 15 seconds.
        root.after(15000,watch)
    # Intercept window-close clicks with `close()`.
    root.protocol('WM_DELETE_WINDOW',close)
    # Render the initial screen based on the current `CONFIG` state.
    render()
    # Start the 120ms background-queue polling timer.
    root.after(120,poll)
    # Start the periodic server revocation watcher after an initial 500ms delay.
    root.after(500,watch)
    # Enter the Tkinter GUI event loop.
    root.mainloop()


# Decorate `setup_lock()` as a context manager that enforces a single open Setup GUI instance.
@contextmanager
# Define `setup_lock()` using an OS-level non-blocking file lock on `~/.ai-receipt/setup.lock`.
def setup_lock():
    # Ensure the AI Receipt home directory exists before opening the lock file.
    HOME.mkdir(parents=True,exist_ok=True)
    # Open (or create) `setup.lock` in binary append/read mode and keep it open for the GUI lifetime.
    with (HOME/'setup.lock').open('a+b') as f:
        # Seek to the end of the file to check whether it is currently zero bytes long.
        f.seek(0,2)
        # Write a single byte if empty because Windows `msvcrt.locking` requires at least 1 byte to lock.
        if f.tell()==0:
            # Write one placeholder byte.
            f.write(b'0')
            # Flush the byte to the OS before locking from byte 0.
            f.flush()
        # Rewind to byte offset 0 so the 1-byte lock always covers the first byte.
        f.seek(0)
        # Attempt to acquire a non-blocking exclusive OS lock on the lock file.
        try:
            # Use Windows `msvcrt.locking` in non-blocking mode (`LK_NBLCK`).
            if sys.platform=='win32':
                # Import Windows-only `msvcrt` module locally.
                import msvcrt
                # Lock 1 byte at the current file position; raises `OSError` if already locked.
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            # Use POSIX `fcntl.flock` on macOS and Linux.
            else:
                # Import POSIX-only `fcntl` module locally.
                import fcntl
                # Acquire an exclusive non-blocking advisory lock (`LOCK_EX | LOCK_NB`).
                fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        # Convert OS lock contention into a clear user-facing error explaining Setup is already open.
        except OSError:
            # Tell the user to switch to the existing Setup window.
            raise ValueError('AI Receipt Setup is already open. Use the existing window.')
        # Hold the lock open while the GUI runs inside the `with setup_lock():` block.
        yield


# Define `main()` to handle frozen runtime dispatch, build self-testing, first-run install, and GUI launch.
def main():
    # Route `--runtime <script> [args...]` invocations to the corresponding hook or background worker.
    if len(sys.argv)>2 and sys.argv[1]=='--runtime':
        # Dispatch and return its result immediately without opening any GUI.
        return dispatch(sys.argv[2],sys.argv[3:])
    # Support `--self-test` during packaging/CI to confirm bundled GUI and OTLP protobuf imports load.
    if '--self-test' in sys.argv:
        # Verify Tkinter is bundled and importable.
        import tkinter
        # Verify OpenTelemetry protobuf trace request definitions are bundled and importable.
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        # Print confirmation message expected by packaging smoke tests.
        print('AI Receipt runtime imports OK')
        # Exit cleanly after self-test passes.
        return
    # If running as a frozen exe outside the install directory, install and relaunch from there.
    if install_executable():
        # Exit the temporary copy once the installed copy has been launched.
        return
    # Acquire the single-instance lock and launch the Tkinter setup GUI.
    with setup_lock():
        # Run the blocking Tkinter GUI event loop until the user closes Setup.
        gui()

# Execute `main()` when invoked as the entry point (or frozen executable).
if __name__=='__main__':
    # Catch top-level setup errors and display them appropriately for runtime vs GUI modes.
    try:
        # Run the main dispatcher/GUI entry point.
        main()
    # Handle any uncaught exception during startup or setup.
    except Exception as exc:
        # Re-raise in `--runtime` mode so caller diagnostics/tracebacks are preserved if needed.
        if len(sys.argv)>1 and sys.argv[1]=='--runtime':
            # Propagate exception directly in runtime mode.
            raise
        # In GUI mode, try showing a Tkinter error dialog; fall back to stderr if Tk cannot start.
        try:
            # Import `messagebox` locally in case Tkinter was not yet initialized.
            from tkinter import messagebox
            # Display a friendly error message in a popup dialog.
            messagebox.showerror('AI Receipt Setup',friendly(exc))
        # Fall back to printing to stderr if showing a GUI dialog fails (e.g., headless environment).
        except Exception:
            # Write the friendly error text to standard error.
            print(friendly(exc),file=sys.stderr)
        # Exit with non-zero status code 1 to signal failure.
        sys.exit(1)
