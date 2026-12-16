/* ============================================================================
 * File: vscode-extension/extension.js
 * Purpose in project:
 *   Main VS Code extension entry point ("AI Receipt Connect") running inside
 *   the local Windows VS Code UI host.
 * Responsibilities:
 *   1. Extract and keep the bundled Python runtime scripts up to date in %LOCALAPPDATA%.
 *   2. Handle deep-link pairing URIs (vscode://aireceipt-local.ai-receipt-connect/connect)
 *      using a PKCE-style verifier/challenge exchange with the AI Receipt server.
 *   3. Configure Copilot / Chat OpenTelemetry settings safely (with backup and restore).
 *   4. Start and supervise the local Python OTLP telemetry relay and workspace hooks.
 *   5. Expose VS Code commands and status bar health checks to the developer.
 * ============================================================================ */
// Enforce JavaScript strict mode to catch accidental globals and silent assignment errors.
'use strict';
// Import the VS Code Extension Host API for commands, UI prompts, settings, and status bar items.
const vscode = require('vscode');
// Import Node's filesystem module for copying runtime scripts and reading/hashing hook files.
const fs = require('node:fs');
// Import Node's path module for building Windows-safe filesystem paths.
const path = require('node:path');
// Import Node's os module for reading the user's home directory and machine hostname.
const os = require('node:os');
// Import Node's crypto module for PKCE challenge generation and SHA-256 hook file verification.
const crypto = require('node:crypto');
// Import spawn to launch Python 3.12 child processes (bridge CLI and local telemetry relay).
const { spawn } = require('node:child_process');
// Async sleep helper used while polling the pairing exchange endpoint and relay startup health.
const sleep = ms => new Promise(r => setTimeout(r, ms));
// Extension-wide state: VS Code context, status bar item, relay process, busy locks, poll timer, stop flag, and runtime path cache.
let context, status, relay, relayBusy, connecting=false, preferenceBusy=false, timer, stopped=false, runtime;
// Canonical publisher.name extension ID used both in package.json and as the URI handler authority.
const ID='aireceipt-local.ai-receipt-connect';
// Arguments passed to the Windows `py` launcher to ensure Python 3.12 is selected consistently.
const pythonArgs=['-3.12'];

// Guard function ensuring the extension only runs in local Windows VS Code (not remote SSH/WSL/Containers).
function requireLocal(){
  // Reject non-Windows hosts or any remote VS Code session because hooks and relay depend on local Windows Python.
  if(process.platform!=='win32'||vscode.env.remoteName)throw new Error('This release supports local Windows VS Code only (Python 3.12 required).');
}

// Validate and normalize a user- or URI-supplied server URL into a strict origin string.
function origin(raw){
  // Parse the raw string with the standard WHATWG URL parser (throws automatically on malformed URLs).
  const u=new URL(raw);
  // Allow only clean root origins: HTTPS anywhere, or plain HTTP strictly on loopback hosts for local development.
  if(u.username||u.password||u.search||u.hash||u.pathname!=='/'||!(u.protocol==='https:'||(u.protocol==='http:'&&['localhost','127.0.0.1','[::1]'].includes(u.hostname))))throw new Error('Use an HTTPS AI Receipt server or localhost for development.');
  // Return only scheme + host + port so trailing slashes or extra parts are stripped.
  return u.origin;
}

// Copy the extension's Python runtime folder into a stable %LOCALAPPDATA% path and return that path.
function prepare(){
 // Confirm we are running locally on Windows before touching local user directories.
 requireLocal();
 // Return the cached runtime directory immediately if prepare() already ran in this session.
 if(runtime)return runtime;
 // Store extracted runtime scripts under %LOCALAPPDATA%\AIReceipt\extension-runtime (falling back to home dir).
 const base=path.join(process.env.LOCALAPPDATA||os.homedir(),'AIReceipt','extension-runtime');
 // Locate the bundled runtime scripts shipped inside the installed VSIX extension directory and stamp the current version.
 const source=path.join(context.extensionPath,'runtime'), release='0.2.5';
 // Helper that refreshes a versioned runtime folder only if its release stamp file does not match the current release.
 function update(target){
   // Stamp file tracking which extension release last wrote files into this target folder.
   const stamp=path.join(target,'.aireceipt-release');
   // Skip copying if this folder is already at the current release version.
   if(fs.existsSync(stamp)&&fs.readFileSync(stamp,'utf8')===release)return;
   // Ensure the target directory exists, then recursively overwrite all Python runtime files from the extension bundle.
   fs.mkdirSync(target,{recursive:true});fs.cpSync(source,target,{recursive:true,force:true});
   // Write the release marker file so subsequent prepare() calls skip redundant disk copies.
   fs.writeFileSync(stamp,release);
 }
 // Install/update the runtime directory for the active release version.
 const next=path.join(base,release);update(next);
 // Existing managed hooks use absolute versioned script paths. Update the
 // earlier runtime copies too, so no second workspace setup is necessary.
 for(const version of ['0.2.0','0.2.1','0.2.2','0.2.3','0.2.4']){
   // Compute the legacy versioned runtime folder path.
   const old=path.join(base,version);
   // Refresh the legacy folder in place if an older extension release previously initialized it.
   if(fs.existsSync(path.join(old,'extension_bridge.py')))update(old);
 }
 // Cache the active runtime path for future calls and return it.
 runtime=next;return runtime;
}

// Invoke extension_bridge.py synchronously-over-stdio as a short-lived Python child process for local state & API actions.
function bridge(action,data={}){
  // Wrap the child process lifecycle in a Promise that resolves with parsed JSON `result` or rejects with an Error.
  return new Promise((resolve,reject)=>{
    // Hold the spawned child process handle.
    let child;
    // Attempt to spawn `py -3.12 <runtime>/extension_bridge.py <action>` with a hidden console window.
    try{
      child=spawn('py',[...pythonArgs,path.join(prepare(),'extension_bridge.py'),action],{windowsHide:true,stdio:['pipe','pipe','ignore']});
    }catch(e){
      // Reject immediately if prepare() or spawn() threw synchronously.
      reject(e);return;
    }
    // Accumulate UTF-8 JSON output printed by extension_bridge.py on stdout.
    let out='';
    // Enforce a 30-second timeout so a hung local Python command cannot stall the extension UI forever.
    const t=setTimeout(()=>{child.kill();reject(new Error('Local integration timed out.'));},30000);
    // Handle spawn errors (most commonly missing Python 3.12 or missing `py` launcher).
    child.on('error',()=>{clearTimeout(t);reject(new Error('Python 3.12 is required. Install it or enable the Windows py launcher.'));});
    // Collect stdout chunks while guarding against runaway output exceeding 100 KB.
    child.stdout.on('data',b=>{out+=b;if(out.length>100000){child.kill();reject(new Error('Invalid local integration response'));}});
    // Ignore EPIPE errors on stdin if the child exits before reading the payload.
    child.stdin.on('error',()=>{});
    // Parse the JSON response once the bridge script exits and clear the timeout timer.
    child.on('close',()=>{
      // Cancel the 30-second watchdog timer now that the child process exited.
      clearTimeout(t);
      // Decode the JSON envelope `{result}` or `{error, status}`.
      try{
        // Parse accumulated stdout text as JSON.
        const r=JSON.parse(out);
        // Propagate structured bridge errors along with any HTTP status code returned by the backend.
        if(r.error){const e=new Error(r.error);e.status=r.status;reject(e);}
        // Otherwise resolve the Promise with the bridge result payload.
        else resolve(r.result);
      }catch{
        // Surface a clear setup hint if stdout was empty or non-JSON.
        reject(new Error('Local integration failed. Check Python 3.12 and the extension installation.'));
      }
    });
    // Send the JSON request payload to the bridge script's stdin and close the stream to signal EOF.
    child.stdin.end(JSON.stringify(data));
  });
}

// Perform a JSON POST request against the AI Receipt backend during the device pairing handshake.
async function api(base,route,data){
  // Send a POST request with redirect blocking and a 12-second timeout.
  const res=await fetch(base+route,{method:'POST',redirect:'error',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),signal:AbortSignal.timeout(12000)});
  // Throw a descriptive error if the server rejected the pairing request.
  if(!res.ok)throw new Error(`Connection server returned HTTP ${res.status}. Restart the connection if it expired.`);
  // Parse and return the JSON response body.
  return res.json();
}

// Construct the loopback base URL for the local Python telemetry relay using its port and per-device relay key.
const relayBase=cfg=>`http://127.0.0.1:${cfg.relay_port}/${cfg.relay_key}`;

// Probe the local telemetry relay's /health endpoint to verify it is running and belongs to AI Receipt.
async function relayReady(cfg){
  // Query /health with a short 1.2-second timeout and confirm the expected JSON signature.
  try{
    const r=await fetch(relayBase(cfg)+'/health',{redirect:'error',signal:AbortSignal.timeout(1200)});
    return r.ok&&(await r.json()).relay==='ai-receipt';
  }catch{
    // Treat network/timeout errors as the relay not being ready yet.
    return false;
  }
}

// Gracefully stop the running local telemetry relay process by closing its stdin pipe.
function stopRelay(){
  // Only signal shutdown if a relay child process handle is currently active.
  if(relay){
    // Closing stdin tells telemetry_relay.py's stdin-watcher thread to exit cleanly.
    relay.stdin.end();
    // Clear the reference so a fresh relay can be started later.
    relay=null;
  }
}

// Detect whether VS Code settings or inherited OS environment variables force OTel prompt content capture.
function privacyConflict(){
  // Read the current merged VS Code workspace/user configuration.
  const c=vscode.workspace.getConfiguration();
  // Return true if either VS Code Copilot/AgentHost content capture is enabled or an OTel env var captures message content.
  return ['github.copilot.chat.otel.captureContent','chat.agentHost.otel.captureContent'].some(k=>c.get(k)===true)||['COPILOT_OTEL_CAPTURE_CONTENT','OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT','OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT'].some(k=>/^(true|1|SPAN_ONLY|EVENT_ONLY|SPAN_AND_EVENT)$/i.test(process.env[k]||''));
}

// Check if VS Code inherited external OpenTelemetry exporter environment variables that could override managed settings.
function inheritedExporter(){
  // Return true if any standard Copilot or OTLP endpoint/header environment variable is set in the process environment.
  return ['COPILOT_OTEL_ENDPOINT','OTEL_EXPORTER_OTLP_ENDPOINT','OTEL_EXPORTER_OTLP_TRACES_ENDPOINT','OTEL_EXPORTER_OTLP_HEADERS','OTEL_EXPORTER_OTLP_TRACES_HEADERS'].some(k=>!!process.env[k]);
}

// Ensure the local Python OTLP telemetry relay is running and healthy for the paired configuration.
async function ensureRelay(cfg){
  // Refuse to start telemetry if content capture is enabled elsewhere, protecting user prompt privacy.
  if(privacyConflict()){stopRelay();throw new Error('Content capture is enabled by settings or inherited environment. Turn it off before starting AI Receipt telemetry.');}
  // Require a valid paired relay key and port before attempting to spawn the relay.
  if(!cfg?.relay_key||!cfg.relay_port)throw new Error('Connect through the dashboard first.');
  // Coalesce concurrent ensureRelay() calls onto the same in-flight startup Promise.
  if(relayBusy)return relayBusy;
  // Launch the relay startup sequence and store its Promise in relayBusy until settled.
  relayBusy=(async()=>{
    // If an existing relay (e.g. from another VS Code window) is already healthy on that port, reuse it.
    if(await relayReady(cfg))return;
    // Terminate any stale child reference before spawning a fresh relay process.
    stopRelay();
    // Spawn telemetry_relay.py with stdin piped (used as a shutdown signal) and stdio hidden on Windows.
    const child=spawn('py',[...pythonArgs,path.join(prepare(),'telemetry_relay.py')],{windowsHide:true,stdio:['pipe','ignore','ignore']});
    // Track this child process as the active relay instance.
    relay=child;
    // Clear the module reference if spawning fails.
    child.on('error',()=>{if(relay===child)relay=null;});
    // Clear the module reference when the relay process terminates.
    child.on('close',()=>{if(relay===child)relay=null;});
    // Ignore stdin pipe errors if the relay exits unexpectedly.
    child.stdin.on('error',()=>{});
    // Poll /health up to 16 times (4 seconds total) waiting for the local HTTP server to bind and respond.
    for(let i=0;i<16;i++){
      if(await relayReady(cfg))return;
      await sleep(250);
    }
    // Clean up and throw if the relay failed to respond within the startup window.
    stopRelay();throw new Error('Local telemetry relay could not start. Check the extension connection.');
  })();
  // Wait for startup to finish and always clear the concurrency guard in finally.
  try{await relayBusy;}finally{relayBusy=null;}
}

// Update the VS Code bottom-left status bar item's label and hover tooltip.
function setStatus(label,tip){
  // Display a pulse icon followed by the current AI Receipt state label.
  status.text=`$(pulse) AI Receipt: ${label}`;
  // Set the hover tooltip providing actionable guidance.
  status.tooltip=tip;
}

// Build the dictionary of VS Code global settings managed by AI Receipt to route OTel traces to the local relay without content/identity capture.
const managedSettings=cfg=>({
  // Enable Copilot Chat OpenTelemetry export.
  'github.copilot.chat.otel.enabled':true,
  // Use OTLP over HTTP so the local Python relay can receive trace spans.
  'github.copilot.chat.otel.exporterType':'otlp-http',
  // Point Copilot Chat OTel exporter to the authenticated loopback relay base URL.
  'github.copilot.chat.otel.otlpEndpoint':relayBase(cfg),
  // Keep raw prompt/completion content capture disabled in Copilot OTel telemetry.
  'github.copilot.chat.otel.captureContent':false,
  // Keep user identity attributes disabled in Copilot OTel telemetry.
  'github.copilot.chat.otel.captureIdentity':false,
  // Enable Agent Host OpenTelemetry export for newer VS Code chat builds.
  'chat.agentHost.otel.enabled':true,
  // Use OTLP over HTTP for Agent Host telemetry as well.
  'chat.agentHost.otel.exporterType':'otlp-http',
  // Point Agent Host directly to the relay's /v1/traces endpoint.
  'chat.agentHost.otel.otlpEndpoint':relayBase(cfg)+'/v1/traces',
  // Keep content capture disabled in Agent Host telemetry.
  'chat.agentHost.otel.captureContent':false,
  // Keep user identity capture disabled in Agent Host telemetry.
  'chat.agentHost.otel.captureIdentity':false,
  // Enable VS Code chat hooks so `.github/hooks/ai-receipt.json` is executed on prompt events.
  'chat.useHooks':true
});

// Apply managed telemetry and hook settings to VS Code User (Global) settings after backing up original values.
async function configureSettings(cfg){
  // Read configuration accessor, target settings map, existing backup, and previously applied map.
  const c=vscode.workspace.getConfiguration(), values=managedSettings(cfg), backup=context.globalState.get('settingsBackup',{}), oldApplied=context.globalState.get('settingsApplied',{});
  // Clone the previously applied settings map so we can record newly updated entries incrementally.
  const applied={...oldApplied};
  // Track any settings that could not be written or remain overridden by workspace/policy scopes.
  const conflicts=[];
  // Iterate through every managed setting key/value pair.
  for(const [k,v] of Object.entries(values)){
    // Attempt to inspect, back up, update, and verify each setting safely.
    try{
      // Inspect whether VS Code recognizes this setting schema in the current IDE version.
      const inspect=c.inspect(k);
      // Skip unrecognized settings (allowing optional newer keys like agentHost/captureIdentity on older VS Code versions).
      if(!inspect){if(!k.includes('agentHost')&&!k.endsWith('captureIdentity'))conflicts.push(k);continue;}
      // Save the user's original global value only once before our first modification.
      if(!Object.hasOwn(backup,k))backup[k]={defined:inspect.globalValue!==undefined,value:inspect.globalValue};
      // Persist the backup immediately so a partial failure can still be restored cleanly.
      await context.globalState.update('settingsBackup',backup);
      // Write the managed setting into VS Code User (Global) settings.
      await c.update(k,v,vscode.ConfigurationTarget.Global);
      // Record the exact value we wrote so restoreSettings() only reverts untouched managed values.
      applied[k]=v;
      // Persist the updated applied-settings map.
      await context.globalState.update('settingsApplied',applied);
      // Detect if a workspace or enterprise policy setting overrides the global value we just wrote.
      if(c.get(k)!==v)conflicts.push(k);
    }catch{
      // Record a conflict if writing the setting threw an error.
      conflicts.push(k);
    }
  }
  // Warn the user if any required settings are blocked or overridden and return whether all succeeded.
  if(conflicts.length){vscode.window.showWarningMessage('Some AI Receipt settings are overridden or unavailable. Review: '+conflicts.join(', '));return false;}
  // All managed settings were applied cleanly with no conflicts.
  return true;
}

// Restore backed-up VS Code Global settings on disconnect if the user has not manually changed them since.
async function restoreSettings(){
  // Load configuration accessor along with the saved backup and applied-value maps.
  const c=vscode.workspace.getConfiguration(),backup=context.globalState.get('settingsBackup',{}),applied=context.globalState.get('settingsApplied',{});
  // Check each setting we previously modified.
  for(const [k,v] of Object.entries(applied)){
    // Revert the global setting to its prior value (or undefined to remove it) only if it still equals our applied value.
    try{if(c.inspect(k)?.globalValue===v)await c.update(k,backup[k]?.defined?backup[k].value:undefined,vscode.ConfigurationTarget.Global);}catch{}
  }
  // Clear stored backup metadata after restoration completes.
  await context.globalState.update('settingsBackup',{});
  // Clear stored applied-settings metadata.
  await context.globalState.update('settingsApplied',{});
}

// Prompt the user with a multi-select QuickPick to confirm or update their account answer/optimisation permissions.
async function preferences(){
 // Avoid opening overlapping preference dialogs if one is already open; return current status instead.
 if(preferenceBusy)return await bridge('status');
 // Acquire the preference dialog lock.
 preferenceBusy=true;
 // Always release the lock in finally even if the bridge or UI throws.
 try{
 // Load the current device configuration and permission flags from extension_bridge.py.
 const cfg=await bridge('status');if(!cfg)throw new Error('Connect first.');
 // On first-time policy review, pre-select recommended privacy-safe defaults.
 const first=!cfg.answerPolicyReviewed;
 // Define the list of configurable account permission toggles displayed in the QuickPick.
 const opts=[
 // Toggle private caching of eligible completed answers for personal reuse.
 {label:'Automatic private response caching',description:'Save eligible completed answers on your AI Receipt server for your account; no per-answer approval',key:'cache',picked:first||cfg.cache},
 // Toggle transient prompt matching against the organization's cached prompt index.
 {label:'Organisation prompt matching',description:'Send eligible prompt text for transient server matching',key:'matching',picked:first||cfg.matching},
 // Toggle automatic team-wide sharing of eligible non-confidential answers.
 {label:'Automatically share eligible answers with my authorised team',description:'Account-level permission; full non-confidential answers stored for seven days; requires caching and matching',key:'autoShare',picked:cfg.autoShare},
 // Toggle prompt compression review for eligible non-sensitive prompts.
 {label:'Caveman compression',description:'Send eligible non-sensitive prompt to the configured backend for review',key:'compression',picked:first||cfg.compression},
 // Toggle local Git repository file indexing for context-aware assistance.
 {label:'Local repository indexing',description:'Read relevant source files in approved Git workspaces',key:'repo',picked:first||cfg.repo},
 // Toggle optional cloud routing for eligible standalone non-sensitive prompts.
 {label:'Cloud routing of eligible non-sensitive standalone prompts',description:'Optional — only when the adapter supplies complete routing context',key:'routing',picked:cfg.routing}];
 // Present the multi-select QuickPick dialog to the user.
 const selected=await vscode.window.showQuickPick(opts,{canPickMany:true,title:'AI Receipt — one-time answer and optimisation permissions',placeHolder:'Confirm selected permissions for this account; deselect anything you do not allow'});
 // If the user dismissed the dialog with Escape, notify the bridge that review was cancelled.
 if(!selected)return await bridge('preferences',{cancelled:true,expected_relay_key:cfg.relay_key});
 // Send the boolean state of every option plus expected_relay_key to extension_bridge.py to persist on the server/locally.
 const result=await bridge('preferences',{...Object.fromEntries(opts.map(o=>[o.key,selected.some(s=>s.key===o.key)])),expected_relay_key:cfg.relay_key});
 // Confirm to the user that preferences were saved and return the updated config.
 vscode.window.showInformationMessage('AI Receipt preferences saved. Eligible answers are handled automatically; reuse remains your choice.');return result;
 }finally{preferenceBusy=false;}
}

// Install `.github/hooks/ai-receipt.json` into a trusted local workspace folder chosen by the user.
async function configureWorkspace(){
  // Verify the extension is running in local Windows VS Code.
  requireLocal();
  // Require VS Code Workspace Trust before writing executable hook configurations.
  if(!vscode.workspace.isTrusted){vscode.window.showWarningMessage('Trust the workspace before installing AI Receipt hooks.');return false;}
  // Collect open local filesystem workspace folders (excluding virtual/remote filesystems).
  const folders=(vscode.workspace.workspaceFolders||[]).filter(f=>f.uri.scheme==='file');
  // Ask the user to open a project folder if no local folder is currently open.
  if(!folders.length){vscode.window.showInformationMessage('Open your developer project folder, then run AI Receipt: Configure current workspace.');return false;}
  // Automatically select the sole folder, or ask the user to pick one in multi-root workspaces.
  const folder=folders.length===1?folders[0]:await vscode.window.showWorkspaceFolderPick({placeHolder:'Choose the workspace to integrate'});
  // Abort cleanly if the user cancelled the folder picker.
  if(!folder)return false;
  // Offer the three supported VS Code Copilot hook integration modes.
  const modes=[{label:'Local (legacy) harness',description:'Prompt blocking where supported; deprecated by VS Code',mode:'legacy'},{label:'Copilot harness — prompt transformation',description:'Prompt submission reuse plus supported rewrite hook; cancellation depends on installed harness',mode:'transform'},{label:'Copilot harness — observation only',description:'Prompt submission reuse and recommendations without prompt transformation',mode:'observe'}];
  // Ask the user which Copilot harness mode matches their VS Code setup.
  const mode=await vscode.window.showQuickPick(modes,{title:'Which Copilot harness does this workspace use?',placeHolder:'Select the harness you actually use'});
  // Abort if no mode was chosen.
  if(!mode)return false;
  // Require explicit modal confirmation because workspace hooks execute locally with VS Code user permissions.
  const approve=await vscode.window.showWarningMessage(`Install AI Receipt hooks in ${folder.name}? Hooks run locally with your VS Code permissions.`,{modal:true},'Install hooks');
  // Abort if the user declined hook installation.
  if(approve!=='Install hooks')return false;
 // Compute the destination hook manifest path inside the selected workspace.
 const target=path.join(folder.uri.fsPath,'.github','hooks','ai-receipt.json');
 // Track whether an existing hook file should be backed up and replaced.
 let replace=false;
 // Prompt before overwriting an existing ai-receipt.json hook file.
 if(fs.existsSync(target)){
   const choice=await vscode.window.showWarningMessage('An AI Receipt hook file already exists. Back it up and replace only this file?',{modal:true},'Back up and replace');
   if(choice!=='Back up and replace')return false;
   replace=true;
 }
 // Ask extension_bridge.py to generate and write `.github/hooks/ai-receipt.json` for the chosen mode.
 const result=await bridge('install',{workspace:folder.uri.fsPath,mode:mode.mode,replace});
 // Load our recorded hook file hashes from globalState so we only delete/upgrade unmodified managed files later.
 const records=context.globalState.get('hooks',{});
 // Store the SHA-256 hash and any backup path of the newly installed hook file.
 records[result.path]={hash:crypto.createHash('sha256').update(fs.readFileSync(result.path)).digest('hex'),backup:result.backup||null};
 // Persist the updated hook registry in VS Code globalState.
 await context.globalState.update('hooks',records);
 // Notify the developer that workspace hooks are ready for the next Copilot chat session.
 vscode.window.showInformationMessage('AI Receipt workspace hooks installed. Start a new Copilot chat.');
 // Indicate successful workspace hook installation.
 return true;
}

// Handle incoming `vscode://aireceipt-local.ai-receipt-connect/connect?...` browser pairing links.
async function handleUri(uri){
  // Prevent overlapping pairing flows if the user clicks Connect multiple times.
  if(connecting)return;
  // Lock the pairing flow while this URI handshake runs.
  connecting=true;
  // Run the full PKCE-style pairing, configuration, and relay startup sequence with error handling.
  try{
    // Confirm local Windows VS Code execution.
    requireLocal();
    // Validate that the URI authority and path match our expected `/connect` handler.
    if(uri.authority!==ID||uri.path!=='/connect')throw new Error('Unsupported AI Receipt link.');
    // Parse query parameters (`server`, `id`, `ticket`) from the deep link.
    const q=new URLSearchParams(uri.query);
    // Validate the server origin and extract connection ID and one-time ticket.
    const base=origin(q.get('server')||''),id=q.get('id')||'',ticket=q.get('ticket')||'';
    // Enforce strict UUID v4-like and 43-char base64url token formats before making any network requests.
    if(!/^[a-f0-9-]{36}$/.test(id)||!/^[A-Za-z0-9_-]{43}$/.test(ticket))throw new Error('Invalid connection link.');
    // Ask the user via modal dialog to confirm pairing this Windows machine to the target server origin.
    const approved=await vscode.window.showWarningMessage(`Connect this Windows device to ${base}? Your dashboard will ask you to approve this device.`,{modal:true},'Continue');
    // Abort if the user cancelled the confirmation dialog.
    if(approved!=='Continue')return;
    // Check whether this Windows profile already holds an active device pairing.
    const previous=await bridge('status');
    // Warn before replacing an existing device connection on the same Windows user profile.
    if(previous?.relay_key){
      const choice=await vscode.window.showWarningMessage('This Windows profile is already connected. Reconnecting will sign out the previous device account and remove its managed hooks and settings.',{modal:true},'Reconnect');
      if(choice!=='Reconnect')return;
    }
    // Generate a high-entropy PKCE verifier and its SHA-256 challenge so only this extension instance can claim the paired token.
    const verifier=crypto.randomBytes(32).toString('base64url'),challenge=crypto.createHash('sha256').update(verifier).digest('base64url');
    // Claim the connection session on the backend with the ticket, challenge, and a truncated device label.
    await api(base,`/api/connect/${id}/claim`,{ticket,challenge,label:`VS Code · ${os.hostname()}`.slice(0,120)});
    // Update the status bar with the short verification code for visual confirmation in the browser dashboard.
    setStatus('approve in browser',`Match verification ${challenge.slice(0,8)} in your dashboard`);
    // Tell the user which 8-character verification prefix to approve in their browser tab.
    vscode.window.showInformationMessage(`AI Receipt verification: ${challenge.slice(0,8)}. Return to the original dashboard tab and approve the matching device.`);
 // Hold the exchange polling result and set a 5-minute (300,000 ms) approval deadline.
 let result;const deadline=Date.now()+300000;
 // Poll `/exchange` every 2.5 seconds until the browser approves the device, the deadline passes, or the extension deactivates.
 while(Date.now()<deadline&&!stopped){
   result=await api(base,`/api/connect/${id}/exchange`,{verifier});
   if(result.state==='paired')break;
   await sleep(2500);
 }
 // Fail if polling timed out without reaching the `paired` state.
 if(result?.state!=='paired')throw new Error('Connection expired. Click Connect again.');
 // Persist the newly issued device token via extension_bridge.py; revoke it server-side if local saving fails.
 let cfg;
 try{
   // Clear old local hooks/settings if replacing a prior paired device.
   if(previous?.relay_key)await clearLocal();
   // Save the server URL and device token securely via the local bridge.
   cfg=await bridge('save',{url:base,token:result.token});
 }catch(e){
   // Best-effort server-side logout so an unsaved token does not remain orphaned on the backend.
   try{await fetch(base+'/api/logout',{method:'POST',redirect:'error',headers:{Authorization:'Bearer '+result.token,'Content-Type':'application/json'},body:'{}',signal:AbortSignal.timeout(5000)});}catch{}
   throw e;
 }
 // Scrub the raw bearer token from memory after saving it via the bridge.
 delete result.token;
 // Remember the connected server origin in globalState for the `AI Receipt: Connect` command.
 await context.globalState.update('server',base);
 // Update the status bar to indicate pairing succeeded and configuration is starting.
 setStatus('authorised','Device paired; configuring telemetry');
 // Collect the user's answer/optimisation preferences immediately after pairing.
 cfg=await preferences();
 // Apply managed VS Code telemetry and hook settings.
 const telemetry=await configureSettings(cfg);
 // Install workspace hooks if a trusted local folder is open.
 const hooks=await configureWorkspace();
 // Start and health-check the local Python telemetry relay.
 await ensureRelay(cfg);
 // Notify the backend that device setup completed cleanly when telemetry, hooks, and environment are all clean.
 if(telemetry&&hooks&&!inheritedExporter()){try{await bridge('configured',{id});}catch{}}
 // Update the status bar to reflect an active paired device.
 setStatus('paired','Device authorised. Verify real Copilot usage using Check connection and the dashboard.');
 // Warn about inherited OTel env vars if present; otherwise offer a one-click VS Code window reload so Copilot picks up the new settings.
 if(inheritedExporter()){
   vscode.window.showWarningMessage('AI Receipt is paired. Fully exit all VS Code windows and reopen VS Code normally from the Start menu, not using setup.py launch. Inherited OTel environment variables can override the new settings.');
 }else{
   const answer=await vscode.window.showInformationMessage('AI Receipt is paired. Reload VS Code once so Copilot uses the updated telemetry settings, then submit a new prompt.','Reload window');
   if(answer==='Reload window')await vscode.commands.executeCommand('workbench.action.reloadWindow');
 }
  }catch(e){
    // Surface any pairing or setup error in both the status bar and an error notification.
    setStatus('attention needed','Open AI Receipt: Check connection or reconnect');
    vscode.window.showErrorMessage('AI Receipt: '+e.message);
  }finally{
    // Release the pairing lock whether pairing succeeded, failed, or was cancelled.
    connecting=false;
  }
}

// Verify device authorization against the backend, ensure the local relay is running, and check for setting mismatches.
async function health(){
  // Validate the stored device token with the backend via extension_bridge.py.
  const cfg=await bridge('check');
  // Require a valid paired device before running relay/setting checks.
  if(!cfg?.relay_key)throw new Error('Connect from the dashboard to enable normal VS Code launch.');
  // Ensure the local telemetry relay is alive and responding.
  await ensureRelay(cfg);
  // Compare every recognized managed VS Code setting against its expected value.
  const c=vscode.workspace.getConfiguration(), mismatches=Object.entries(managedSettings(cfg)).filter(([k,v])=>c.inspect(k)&&c.get(k)!==v).map(([k])=>k);
  // Update the status bar to indicate healthy verification.
  setStatus('paired','Device token valid; local trace relay responding.');
  // Show a detailed status message reporting inherited env overrides, setting mismatches, or full readiness.
  vscode.window.showInformationMessage('AI Receipt: device token and local relay verified. '+(inheritedExporter()?'Fully exit VS Code and reopen normally; inherited telemetry settings may override the relay.':mismatches.length?'Settings need review: '+mismatches.join(', '):'Submit a Copilot prompt to verify provider telemetry.'));
}

// Disconnect this device from the AI Receipt server after user confirmation and clean up local settings/hooks.
async function disconnect(){
  // Ask for modal confirmation before revoking the device token on the server.
  if(await vscode.window.showWarningMessage('Revoke this device and restore unchanged telemetry settings? Local cached answers are retained according to their expiry.',{modal:true},'Disconnect')!=='Disconnect')return;
  // Tell extension_bridge.py to revoke the device token on the backend and delete local credentials.
  await bridge('disconnect');
  // Stop the relay, restore VS Code settings, and remove unmodified managed hooks.
  await clearLocal();
}

// Clean up all local extension state (relay process, managed VS Code settings, and unmodified hook files).
async function clearLocal(){
  // Shut down the local Python telemetry relay if running.
  stopRelay();
  // Restore user settings that were backed up prior to AI Receipt configuration.
  await restoreSettings();
  // Retrieve our registry of installed `.github/hooks/ai-receipt.json` files and their expected hashes.
  const records=context.globalState.get('hooks',{});
  // Delete each managed hook file only if its current SHA-256 hash still matches what we installed.
  for(const [file,r] of Object.entries(records)){
    try{if(fs.existsSync(file)&&crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex')===r.hash)fs.unlinkSync(file);}catch{}
  }
  // Clear the tracked hooks map in globalState.
  await context.globalState.update('hooks',{});
  // Reset the status bar item to the disconnected state.
  setStatus('not connected','Open the dashboard to connect');
  // Inform the user that disconnection succeeded and prompt them to reload VS Code.
  vscode.window.showInformationMessage('AI Receipt disconnected. Existing hook backups were retained; reload VS Code.');
}

// Silently upgrade unmodified managed workspace hook files when a new extension release updates the runtime path or schema.
async function upgradeReuseHooks(){
 // Never inspect or rewrite hooks inside untrusted workspaces.
 if(!vscode.workspace.isTrusted)return;
 // Load the tracked hook file records and track whether any record was updated.
 const records=context.globalState.get('hooks',{});let changed=false;
 // Inspect every open workspace folder.
 for(const folder of vscode.workspace.workspaceFolders||[]){
  // Skip non-filesystem virtual workspace folders.
  if(folder.uri.scheme!=='file')continue;
  // Locate `.github/hooks/ai-receipt.json` and check if this extension previously installed it.
  const file=path.join(folder.uri.fsPath,'.github','hooks','ai-receipt.json'), record=records[file];
  // Skip workspaces without a tracked, existing hook file.
  if(!record||!fs.existsSync(file))continue;
  // Attempt to verify hash and upgrade the hook file safely without crashing keepAlive on disk/JSON errors.
  try{
   // Read the hook file and skip upgrading if the user customized it manually (hash mismatch).
   const raw=fs.readFileSync(file);if(crypto.createHash('sha256').update(raw).digest('hex')!==record.hash)continue;
   // Parse the hook JSON while stripping any UTF-8 BOM.
   const cfg=JSON.parse(raw.toString('utf8').replace(/^\uFEFF/,''));
   // Infer which harness mode (`legacy`, `transform`, or `observe`) the existing file uses.
   const mode=cfg.hooks?.UserPromptSubmit?'legacy':cfg.hooks?.userPromptTransformed?'transform':'observe';
   // Determine the current release's expected `hook.py` script path.
   const expected=path.join(prepare(),'hook.py');
   // Flatten all configured hook command entries across event keys.
   const entries=Object.values(cfg.hooks||{}).flat();
   // Skip rewriting if every entry already points to the current `hook.py` and includes the expected submission event.
   if(entries.length&&entries.every(e=>typeof e.powershell==='string'&&e.powershell.includes(expected))&&
       (mode==='legacy'?cfg.hooks?.UserPromptSubmit:cfg.hooks?.userPromptSubmitted))continue;
   // Re-run the bridge installer in place to regenerate the hook manifest for the current release.
   const result=await bridge('install',{workspace:folder.uri.fsPath,mode,replace:true});
   // Update the stored SHA-256 hash to match the upgraded hook file.
   record.hash=crypto.createHash('sha256').update(fs.readFileSync(result.path)).digest('hex');
   // Preserve the earliest backup path if one was created.
   if(result.backup&&!record.backup)record.backup=result.backup;changed=true;
  }catch{}
 }
 // Persist updated hook hashes if at least one workspace hook was upgraded.
 if(changed)await context.globalState.update('hooks',records);
}

// Background supervisor invoked on activation and every 20 seconds to keep the relay, pairing state, and hooks healthy.
async function keepAlive(){
  // Skip background checks while pairing is in progress, after deactivation, or outside local Windows VS Code.
  if(connecting||stopped||process.platform!=='win32'||vscode.env.remoteName)return;
  // Run status verification, relay supervision, hook upgrades, and preference checks safely.
  try{
    // Read local paired state without hitting the network first.
    const cfg=await bridge('status');
    // If not paired yet, show the disconnected status and stop here.
    if(!cfg?.relay_key){setStatus('not connected','Click to check connection');return;}
    // Verify the device token with the backend; clean up local state automatically if the server revoked this device (HTTP 401).
    try{await bridge('check')}catch(e){if(e.status===401&&!connecting&&await bridge('forget_revoked',{key:cfg.relay_key})){await clearLocal();return;}throw e;}
    // Ensure the local OTLP telemetry relay process is running.
    await ensureRelay(cfg);
    // Upgrade any outdated managed workspace hooks if the extension was updated.
    await upgradeReuseHooks();
    // Prompt the user once to review answer/optimisation permissions if they haven't been reviewed yet.
    if(!cfg.answerPolicyReviewed&&!preferenceBusy)await preferences();
    // Reflect healthy local relay readiness in the status bar.
    setStatus('local relay ready' ,'Local relay listening; check connection to verify server authorisation.');
  }catch{
    // Show offline status if the server or relay is temporarily unreachable.
    setStatus('offline','Check connection for details');
  }
}

// Wrap async VS Code command handlers so thrown errors are displayed cleanly as user notifications.
function safe(fn){
  // Return an async wrapper that catches any rejected Promise and formats the error message.
  return async()=>{try{await fn();}catch(e){vscode.window.showErrorMessage('AI Receipt: '+e.message);}};
}

// VS Code extension activation lifecycle hook called once when the extension starts up.
function activate(ctx){
  // Store the extension context and reset the deactivation stop flag.
  context=ctx;stopped=false;
  // Create the bottom-left status bar item and bind clicking it to the health check command.
  status=vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left,20);
  status.command='aireceipt.health';
  // Display an initial startup status until the first keepAlive() pass completes.
  setStatus('starting','Checking local integration');
  // Make the status bar item visible immediately.
  status.show();
  // Register the status bar item, deep-link URI handler, and all five user commands for automatic disposal on deactivation.
  ctx.subscriptions.push(status,vscode.window.registerUriHandler({handleUri}),vscode.commands.registerCommand('aireceipt.connect',safe(async()=>{const base=origin(context.globalState.get('server')||'http://localhost:8000');await vscode.env.openExternal(vscode.Uri.parse(base+'/'));})),vscode.commands.registerCommand('aireceipt.configure',safe(configureWorkspace)),vscode.commands.registerCommand('aireceipt.preferences',safe(preferences)),vscode.commands.registerCommand('aireceipt.health',safe(health)),vscode.commands.registerCommand('aireceipt.disconnect',safe(disconnect)));
  // Run an immediate startup health/relay check without blocking activate().
  void keepAlive();
  // Schedule periodic background supervision every 20 seconds.
  timer=setInterval(keepAlive,20000);
}

// VS Code extension deactivation lifecycle hook called when VS Code closes or reloads the extension host.
function deactivate(){
  // Signal any in-flight polling loops to stop.
  stopped=true;
  // Clear the 20-second keepAlive interval timer if active.
  if(timer)clearInterval(timer);
  // Gracefully terminate the local Python telemetry relay child process.
  stopRelay();
}

// Export the standard VS Code extension lifecycle entry points.
module.exports={activate,deactivate};
