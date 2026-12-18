'use strict';
const vscode = require('vscode');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const crypto = require('node:crypto');
const { spawn } = require('node:child_process');
const sleep = ms => new Promise(r => setTimeout(r, ms));
let context, status, relay, relayBusy, connecting=false, preferenceBusy=false, timer, stopped=false, runtime;
const ID='aireceipt-local.ai-receipt-connect';
const pythonArgs=['-3.12'];
function requireLocal(){if(process.platform!=='win32'||vscode.env.remoteName)throw new Error('This release supports local Windows VS Code only (Python 3.12 required).');}
function origin(raw){const u=new URL(raw);if(u.username||u.password||u.search||u.hash||u.pathname!=='/'||!(u.protocol==='https:'||(u.protocol==='http:'&&['localhost','127.0.0.1','[::1]'].includes(u.hostname))))throw new Error('Use an HTTPS AI Receipt server or localhost for development.');return u.origin;}
function prepare(){
 requireLocal();
 if(runtime)return runtime;
 const base=path.join(process.env.LOCALAPPDATA||os.homedir(),'AIReceipt','extension-runtime');
 const source=path.join(context.extensionPath,'runtime'), release=context.extension.packageJSON.version;
 function update(target){
   const stamp=path.join(target,'.aireceipt-release');
   if(fs.existsSync(stamp)&&fs.readFileSync(stamp,'utf8')===release)return;
   fs.mkdirSync(target,{recursive:true});fs.cpSync(source,target,{recursive:true,force:true});
   fs.writeFileSync(stamp,release);
 }
 const next=path.join(base,release);update(next);
 // Existing managed hooks use absolute versioned script paths. Update the
 // earlier runtime copies too, so no second workspace setup is necessary.
 for(const version of ['0.2.0','0.2.1','0.2.2','0.2.3','0.2.4','0.2.5','0.2.6','0.2.7']){
   const old=path.join(base,version);
   if(fs.existsSync(path.join(old,'extension_bridge.py')))update(old);
 }
 runtime=next;return runtime;
}
function bridge(action,data={}){return new Promise((resolve,reject)=>{let child;try{child=spawn('py',[...pythonArgs,path.join(prepare(),'extension_bridge.py'),action],{windowsHide:true,stdio:['pipe','pipe','ignore']});}catch(e){reject(e);return;}let out='';const t=setTimeout(()=>{child.kill();reject(new Error('Local integration timed out.'));},30000);child.on('error',()=>{clearTimeout(t);reject(new Error('Python 3.12 is required. Install it or enable the Windows py launcher.'));});child.stdout.on('data',b=>{out+=b;if(out.length>100000){child.kill();reject(new Error('Invalid local integration response'));}});child.stdin.on('error',()=>{});child.on('close',()=>{clearTimeout(t);try{const r=JSON.parse(out);if(r.error){const e=new Error(r.error);e.status=r.status;reject(e);}else resolve(r.result);}catch{reject(new Error('Local integration failed. Check Python 3.12 and the extension installation.'));}});child.stdin.end(JSON.stringify(data));});}
async function api(base,route,data){const res=await fetch(base+route,{method:'POST',redirect:'error',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),signal:AbortSignal.timeout(12000)});if(!res.ok)throw new Error(`Connection server returned HTTP ${res.status}. Restart the connection if it expired.`);return res.json();}
const relayBase=cfg=>`http://127.0.0.1:${cfg.relay_port}/${cfg.relay_key}`;
async function relayReady(cfg){try{const r=await fetch(relayBase(cfg)+'/health',{redirect:'error',signal:AbortSignal.timeout(1200)});return r.ok&&(await r.json()).relay==='ai-receipt';}catch{return false;}}
function stopRelay(){if(relay){relay.stdin.end();relay=null;}}
function privacyConflict(){const c=vscode.workspace.getConfiguration();return ['github.copilot.chat.otel.captureContent','chat.agentHost.otel.captureContent'].some(k=>c.get(k)===true)||['COPILOT_OTEL_CAPTURE_CONTENT','OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT','OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT'].some(k=>/^(true|1|SPAN_ONLY|EVENT_ONLY|SPAN_AND_EVENT)$/i.test(process.env[k]||''));}
function inheritedExporter(){return ['COPILOT_OTEL_ENDPOINT','OTEL_EXPORTER_OTLP_ENDPOINT','OTEL_EXPORTER_OTLP_TRACES_ENDPOINT','OTEL_EXPORTER_OTLP_HEADERS','OTEL_EXPORTER_OTLP_TRACES_HEADERS'].some(k=>!!process.env[k]);}
async function ensureRelay(cfg){if(privacyConflict()){stopRelay();throw new Error('Content capture is enabled by settings or inherited environment. Turn it off before starting AI Receipt telemetry.');}if(!cfg?.relay_key||!cfg.relay_port)throw new Error('Connect through the dashboard first.');if(relayBusy)return relayBusy;relayBusy=(async()=>{if(await relayReady(cfg))return;stopRelay();const child=spawn('py',[...pythonArgs,path.join(prepare(),'telemetry_relay.py')],{windowsHide:true,stdio:['pipe','ignore','ignore']});relay=child;child.on('error',()=>{if(relay===child)relay=null;});child.on('close',()=>{if(relay===child)relay=null;});child.stdin.on('error',()=>{});for(let i=0;i<16;i++){if(await relayReady(cfg))return;await sleep(250);}stopRelay();throw new Error('Local telemetry relay could not start. Check the extension connection.');})();try{await relayBusy;}finally{relayBusy=null;}}
function setStatus(label,tip){status.text=`$(pulse) AI Receipt: ${label}`;status.tooltip=tip;}
const managedSettings=cfg=>({
  'github.copilot.chat.otel.enabled':true,
  'github.copilot.chat.otel.exporterType':'otlp-http',
  'github.copilot.chat.otel.otlpEndpoint':relayBase(cfg),
  'github.copilot.chat.otel.captureContent':false,
  'github.copilot.chat.otel.captureIdentity':false,
  'chat.agentHost.otel.enabled':true,
  'chat.agentHost.otel.exporterType':'otlp-http',
  'chat.agentHost.otel.otlpEndpoint':relayBase(cfg)+'/v1/traces',
  'chat.agentHost.otel.captureContent':false,
  'chat.agentHost.otel.captureIdentity':false,
  'chat.useHooks':true
});
async function configureSettings(cfg){const c=vscode.workspace.getConfiguration(), values=managedSettings(cfg), backup=context.globalState.get('settingsBackup',{}), oldApplied=context.globalState.get('settingsApplied',{});const applied={...oldApplied};const conflicts=[];for(const [k,v] of Object.entries(values)){try{const inspect=c.inspect(k);if(!inspect){if(!k.includes('agentHost')&&!k.endsWith('captureIdentity'))conflicts.push(k);continue;}if(!Object.hasOwn(backup,k))backup[k]={defined:inspect.globalValue!==undefined,value:inspect.globalValue};await context.globalState.update('settingsBackup',backup);await c.update(k,v,vscode.ConfigurationTarget.Global);applied[k]=v;await context.globalState.update('settingsApplied',applied);if(c.get(k)!==v)conflicts.push(k);}catch{conflicts.push(k);}}if(conflicts.length){vscode.window.showWarningMessage('Some AI Receipt settings are overridden or unavailable. Review: '+conflicts.join(', '));return false;}return true;}
async function restoreSettings(){const c=vscode.workspace.getConfiguration(),backup=context.globalState.get('settingsBackup',{}),applied=context.globalState.get('settingsApplied',{});for(const [k,v] of Object.entries(applied)){try{if(c.inspect(k)?.globalValue===v)await c.update(k,backup[k]?.defined?backup[k].value:undefined,vscode.ConfigurationTarget.Global);}catch{}}await context.globalState.update('settingsBackup',{});await context.globalState.update('settingsApplied',{});}
async function preferences(){
 if(preferenceBusy)return await bridge('status');preferenceBusy=true;
 try{
 const cfg=await bridge('status');if(setupStatus(cfg))return health();if(!cfg)throw new Error('Connect first.');
 const first=!cfg.answerPolicyReviewed;
 const opts=[
 {label:'Automatic private response caching',description:'Save eligible completed answers on your AI Receipt server for your account; no per-answer approval',key:'cache',picked:first||cfg.cache},
 {label:'Organisation prompt matching',description:'Send eligible prompt text for transient server matching',key:'matching',picked:first||cfg.matching},
 {label:'Automatically share eligible answers with my authorised team',description:'Account-level permission; full non-confidential answers stored for seven days; requires caching and matching',key:'autoShare',picked:cfg.autoShare},
 {label:'Caveman compression',description:'Send eligible non-sensitive prompt to the configured backend for review',key:'compression',picked:first||cfg.compression},
 {label:'Local repository indexing',description:'Read relevant source files in approved Git workspaces',key:'repo',picked:first||cfg.repo},
 {label:'Cloud routing of eligible non-sensitive standalone prompts',description:'Optional — only when the adapter supplies complete routing context',key:'routing',picked:cfg.routing}];
 const selected=await vscode.window.showQuickPick(opts,{canPickMany:true,title:'AI Receipt — one-time answer and optimisation permissions',placeHolder:'Confirm selected permissions for this account; deselect anything you do not allow'});
 if(!selected)return await bridge('preferences',{cancelled:true,expected_relay_key:cfg.relay_key});
 const result=await bridge('preferences',{...Object.fromEntries(opts.map(o=>[o.key,selected.some(s=>s.key===o.key)])),expected_relay_key:cfg.relay_key});
 vscode.window.showInformationMessage('AI Receipt preferences saved. Eligible answers are handled automatically; reuse remains your choice.');return result;
 }finally{preferenceBusy=false;}
}
async function configureWorkspace(){requireLocal();if(!vscode.workspace.isTrusted){vscode.window.showWarningMessage('Trust the workspace before installing AI Receipt hooks.');return false;}const folders=(vscode.workspace.workspaceFolders||[]).filter(f=>f.uri.scheme==='file');if(!folders.length){vscode.window.showInformationMessage('Open your developer project folder, then run AI Receipt: Configure current workspace.');return false;}const folder=folders.length===1?folders[0]:await vscode.window.showWorkspaceFolderPick({placeHolder:'Choose the workspace to integrate'});if(!folder)return false;const modes=[{label:'Local (legacy) harness',description:'Prompt blocking where supported; deprecated by VS Code',mode:'legacy'},{label:'Copilot harness — prompt transformation',description:'Prompt submission reuse plus supported rewrite hook; cancellation depends on installed harness',mode:'transform'},{label:'Copilot harness — observation only',description:'Prompt submission reuse and recommendations without prompt transformation',mode:'observe'}];const mode=await vscode.window.showQuickPick(modes,{title:'Which Copilot harness does this workspace use?',placeHolder:'Select the harness you actually use'});if(!mode)return false;const approve=await vscode.window.showWarningMessage(`Install AI Receipt hooks in ${folder.name}? Hooks run locally with your VS Code permissions.`,{modal:true},'Install hooks');if(approve!=='Install hooks')return false;
 const target=path.join(folder.uri.fsPath,'.github','hooks','ai-receipt.json');let replace=false; if(fs.existsSync(target)){const choice=await vscode.window.showWarningMessage('An AI Receipt hook file already exists. Back it up and replace only this file?',{modal:true},'Back up and replace');if(choice!=='Back up and replace')return false;replace=true;}
 const result=await bridge('install',{workspace:folder.uri.fsPath,mode:mode.mode,replace});const records=context.globalState.get('hooks',{});records[result.path]={hash:crypto.createHash('sha256').update(fs.readFileSync(result.path)).digest('hex'),backup:result.backup||null};await context.globalState.update('hooks',records);vscode.window.showInformationMessage('AI Receipt workspace hooks installed. Start a new Copilot chat.');return true;}
async function handleUri(uri){if(connecting)return;connecting=true;try{requireLocal();if(uri.authority!==ID||uri.path!=='/connect')throw new Error('Unsupported AI Receipt link.');const q=new URLSearchParams(uri.query);const base=origin(q.get('server')||''),id=q.get('id')||'',ticket=q.get('ticket')||'';if(!/^[a-f0-9-]{36}$/.test(id)||!/^[A-Za-z0-9_-]{43}$/.test(ticket))throw new Error('Invalid connection link.');const approved=await vscode.window.showWarningMessage(`Connect this Windows device to ${base}? Your dashboard will ask you to approve this device.`,{modal:true},'Continue');if(approved!=='Continue')return;const previous=await bridge('status');if(setupStatus(previous))return health();if(previous?.relay_key){const choice=await vscode.window.showWarningMessage('This Windows profile is already connected. Reconnecting will sign out the previous device account and remove its managed hooks and settings.',{modal:true},'Reconnect');if(choice!=='Reconnect')return;}const verifier=crypto.randomBytes(32).toString('base64url'),challenge=crypto.createHash('sha256').update(verifier).digest('base64url');await api(base,`/api/connect/${id}/claim`,{ticket,challenge,label:`VS Code · ${os.hostname()}`.slice(0,120)});setStatus('approve in browser',`Match verification ${challenge.slice(0,8)} in your dashboard`);vscode.window.showInformationMessage(`AI Receipt verification: ${challenge.slice(0,8)}. Return to the original dashboard tab and approve the matching device.`);
 let result;const deadline=Date.now()+300000;while(Date.now()<deadline&&!stopped){result=await api(base,`/api/connect/${id}/exchange`,{verifier});if(result.state==='paired')break;await sleep(2500);}if(result?.state!=='paired')throw new Error('Connection expired. Click Connect again.');let cfg;try{if(previous?.relay_key)await clearLocal();cfg=await bridge('save',{url:base,token:result.token});}catch(e){try{await fetch(base+'/api/logout',{method:'POST',redirect:'error',headers:{Authorization:'Bearer '+result.token,'Content-Type':'application/json'},body:'{}',signal:AbortSignal.timeout(5000)});}catch{}throw e;}delete result.token;await context.globalState.update('server',base);setStatus('authorised','Device paired; configuring telemetry');cfg=await preferences();const telemetry=await configureSettings(cfg);const hooks=await configureWorkspace();await ensureRelay(cfg);if(telemetry&&hooks&&!inheritedExporter()){try{await bridge('configured',{id});}catch{}}setStatus('paired','Device authorised. Verify real Copilot usage using Check connection and the dashboard.');if(inheritedExporter()){vscode.window.showWarningMessage('AI Receipt is paired. Fully exit all VS Code windows and reopen VS Code normally from the Start menu, not using setup.py launch. Inherited OTel environment variables can override the new settings.');}else{const answer=await vscode.window.showInformationMessage('AI Receipt is paired. Reload VS Code once so Copilot uses the updated telemetry settings, then submit a new prompt.','Reload window');if(answer==='Reload window')await vscode.commands.executeCommand('workbench.action.reloadWindow');}
 }catch(e){setStatus('attention needed','Open AI Receipt: Check connection or reconnect');vscode.window.showErrorMessage('AI Receipt: '+e.message);}finally{connecting=false;}}
function setupStatus(cfg){
 if(!cfg?.managedBySetup)return false;
 setStatus(cfg.active?'managed by Setup':'setup incomplete','Use AI Receipt Setup to check the connection and manage hooks.');
 return true;
}
async function health(){
 if(setupStatus(await bridge('status'))){
  vscode.window.showInformationMessage('Open AI Receipt Setup and select Check connection to verify this device.');
  return;
 }
 const cfg=await bridge('check');if(!cfg?.relay_key)throw new Error('Connect from the dashboard to enable normal VS Code launch.');await ensureRelay(cfg);const c=vscode.workspace.getConfiguration(), mismatches=Object.entries(managedSettings(cfg)).filter(([k,v])=>c.inspect(k)&&c.get(k)!==v).map(([k])=>k);setStatus('paired','Device token valid; local trace relay responding.');vscode.window.showInformationMessage('AI Receipt: device token and local relay verified. '+(inheritedExporter()?'Fully exit VS Code and reopen normally; inherited telemetry settings may override the relay.':mismatches.length?'Settings need review: '+mismatches.join(', '):'Submit a Copilot prompt to verify provider telemetry.'));}
async function disconnect(){if(await vscode.window.showWarningMessage('Revoke this device and restore unchanged telemetry settings? Local cached answers are retained according to their expiry.',{modal:true},'Disconnect')!=='Disconnect')return;await bridge('disconnect');await clearLocal();}
async function clearLocal(){stopRelay();await restoreSettings();const records=context.globalState.get('hooks',{});for(const [file,r] of Object.entries(records)){try{if(fs.existsSync(file)&&crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex')===r.hash)fs.unlinkSync(file);}catch{}}await context.globalState.update('hooks',{});setStatus('not connected','Open the dashboard to connect');vscode.window.showInformationMessage('AI Receipt disconnected. Existing hook backups were retained; reload VS Code.');}
async function upgradeReuseHooks(){
 if(!vscode.workspace.isTrusted)return;
 const records=context.globalState.get('hooks',{});let changed=false;
 for(const folder of vscode.workspace.workspaceFolders||[]){
  if(folder.uri.scheme!=='file')continue;
  const file=path.join(folder.uri.fsPath,'.github','hooks','ai-receipt.json'), record=records[file];
  if(!record||!fs.existsSync(file))continue;
  try{
   const raw=fs.readFileSync(file);if(crypto.createHash('sha256').update(raw).digest('hex')!==record.hash)continue;
   const cfg=JSON.parse(raw.toString('utf8').replace(/^\uFEFF/,''));
   const mode=cfg.hooks?.UserPromptSubmit?'legacy':cfg.hooks?.userPromptTransformed?'transform':'observe';
   const expected=path.join(prepare(),'hook.py');
   const entries=Object.values(cfg.hooks||{}).flat();
   if(entries.length&&entries.every(e=>typeof e.powershell==='string'&&e.powershell.includes(expected))&&
       (mode==='legacy'?cfg.hooks?.UserPromptSubmit:cfg.hooks?.userPromptSubmitted))continue;
   const result=await bridge('install',{workspace:folder.uri.fsPath,mode,replace:true});
   record.hash=crypto.createHash('sha256').update(fs.readFileSync(result.path)).digest('hex');
   if(result.backup&&!record.backup)record.backup=result.backup;changed=true;
  }catch{}
 }
 if(changed)await context.globalState.update('hooks',records);
}
async function keepAlive(){if(connecting||stopped||process.platform!=='win32'||vscode.env.remoteName)return;try{const cfg=await bridge('status');if(setupStatus(cfg))return;if(!cfg?.relay_key){setStatus('not connected','Click to check connection');return;}try{await bridge('check')}catch(e){if(e.status===401&&!connecting&&await bridge('forget_revoked',{key:cfg.relay_key})){await clearLocal();return;}throw e;}await ensureRelay(cfg);await upgradeReuseHooks();if(!cfg.answerPolicyReviewed&&!preferenceBusy)await preferences();setStatus('local relay ready' ,'Local relay listening; check connection to verify server authorisation.');}catch{setStatus('offline','Check connection for details');}}
function safe(fn){return async()=>{try{await fn();}catch(e){vscode.window.showErrorMessage('AI Receipt: '+e.message);}};}
function activate(ctx){context=ctx;stopped=false;status=vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left,20);status.command='aireceipt.health';setStatus('starting','Checking local integration');status.show();ctx.subscriptions.push(status,vscode.window.registerUriHandler({handleUri}),vscode.commands.registerCommand('aireceipt.connect',safe(async()=>{const base=origin(context.globalState.get('server')||'http://localhost:8000');await vscode.env.openExternal(vscode.Uri.parse(base+'/'));})),vscode.commands.registerCommand('aireceipt.configure',safe(configureWorkspace)),vscode.commands.registerCommand('aireceipt.preferences',safe(preferences)),vscode.commands.registerCommand('aireceipt.health',safe(health)),vscode.commands.registerCommand('aireceipt.disconnect',safe(disconnect)));void keepAlive();timer=setInterval(keepAlive,20000);}
function deactivate(){stopped=true;if(timer)clearInterval(timer);stopRelay();}
module.exports={activate,deactivate};
