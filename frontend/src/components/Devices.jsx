/**
 * File: frontend/src/components/Devices.jsx
 * Purpose in project: Implements the Devices / Connect Tools page where users download the
 *   AI Receipt desktop helper, learn which AI tools are supported, generate fallback pairing
 *   codes, and inspect or revoke their authorised devices.
 * Responsibilities:
 *   - Polls `/api/devices` to keep the list of authorised devices and token expiration times current.
 *   - Checks `/api/desktop/download-status` to enable or disable the Windows installer download link.
 *   - Allows generating manual pairing codes and revoking existing device tokens.
 */

// Import React and hooks for managing device state and lifecycle polling.
import React,{useState,useEffect} from 'react';
// Import the shared API helper for making authenticated backend requests.
import {api} from '../api';
// Import the themed card heading component for consistent section headers.
import {CardHeading} from './OverviewVisuals';

// Shorthand helper for sending JSON POST requests to backend endpoints.
const post=(path,body={})=>api(path,{method:'POST',body:JSON.stringify(body)});

// Main Devices page component managing desktop installer info, pairing fallback, and authorised device list.
export default function Devices(){
 // Track the authorised devices array, installer availability status, error banner, notice banner, and manual pairing code.
 const [devices,setDevices]=useState([]),[available,setAvailable]=useState(null),[error,setError]=useState(''),[notice,setNotice]=useState(''),[code,setCode]=useState('');

 // Fetches the user's current list of authorised devices from the backend.
 async function reload(){
  try{
   // Replace the device list with the latest server response and clear any prior error.
   setDevices(await api('/api/devices'));setError('')
  }catch(e){
   // Surface any network or API error in the alert banner.
   setError(e.message)
  }
 }

 // Load devices and installer availability on mount, and poll the device list every 12 seconds.
 useEffect(()=>{
  // Perform the initial device list fetch.
  reload();
  // Query whether the Windows desktop installer binary has been published on the server.
  api('/api/desktop/download-status').then(setAvailable).catch(e=>setError(e.message));
  // Start a 12-second polling interval so newly approved desktop connections appear automatically.
  const t=setInterval(reload,12000);
  // Clear the polling interval when the component unmounts.
  return()=>clearInterval(t)
 },[]);

 // Prompts for confirmation and revokes an authorised device's backend token.
 async function revoke(d){
  // Confirm with the user before invalidating the device's telemetry and hook authorisation.
  if(!window.confirm(`Revoke ${d.label}? Its telemetry and hook requests will no longer be authorised.`))return;
  try{
   // Send DELETE request to revoke the selected device ID on the server.
   await api(`/api/devices/${d.id}`,{method:'DELETE'});
   // Refresh the device list so the revoked entry disappears immediately.
   await reload();
   // Inform the user to also disconnect in the local desktop app so local editor settings are restored.
   setNotice('Device revoked. Open AI Receipt Setup on that computer to disconnect and restore local settings.')
  }catch(e){
   // Display an error banner if revocation fails.
   setError(e.message)
  }
 }

 // Render two panels: (1) installer/setup instructions + manual pairing, and (2) currently authorised devices.
 return (
 <>
  {/* Panel 1: Desktop setup download, supported AI integrations overview, and manual pairing fallback */}
  <section className="panel connect-panel">
   <CardHeading icon="usage" title="Connect your AI tools"/>
   <p>Install once, sign in through your browser, then choose your detected AI tools. No pairing codes or mandatory extensions.</p>
   {/* Download row for the Windows setup executable */}
   <div className="memberrow">
    <div>
     <b>AI Receipt Setup for Windows</b>
     <small>Reusable installer · no connection ticket in the download</small>
    </div>
    {/* Enable download link when published; otherwise show a disabled placeholder button */}
    {available?.windows?<a className="primary" href="/api/desktop/windows.exe" download>Download installer</a>:<button className="secondary" disabled>Installer not published</button>}
   </div>
   {/* Show developer build instructions if the backend reports the Windows executable is not yet published */}
   {available&& !available.windows&&<p>For the current developer build, open <code>Start-AI-Receipt.cmd</code> from the extracted AI Receipt folder. Your service operator can publish the Windows executable when built.</p>}
   {/* Step-by-step connection instructions and supported tool capability matrix */}
   <div className="connect-install">
    <b>How to connect</b>
    <p>Open AI Receipt Setup, select Connect, approve in your browser, then select installed applications. For Copilot optimisations, choose a trusted workspace and the supported harness. The helper can start at Windows sign-in if allowed.</p>
    {/* List each supported AI tool and its capture/optimisation capabilities */}
    {[['GitHub Copilot (VS Code)','Native usage traces and supported optimisation hooks'],['Copilot CLI · Claude Code · Codex CLI','Opt-in local usage metadata; Claude prompt review is optional'],['Gemini CLI','Experimental telemetry and optional prompt review'],['Cursor','Tool activity only']].map(([label,desc])=>(
     <div className="memberrow" key={label}>
      <div>
       <b>{label}</b>
       <small>{desc}</small>
      </div>
     </div>
    ))}
    <p>Actual capabilities depend on provider, installed version and permissions. Browser-only AI chats are not supported by this installer.</p>
   </div>
   {/* Display error or informational status notices when present */}
   {error&&<p className="alert" role="alert">{error}</p>}
   {notice&&<p role="status">{notice}</p>}
   {/* Collapsible troubleshooting section for generating a manual CLI pairing code */}
   <details>
    <summary>Advanced: manual pairing fallback</summary>
    {/* Request a one-time pairing code from the server and display it in a read-only field */}
    <button className="secondary" onClick={async()=>{try{setCode((await post('/api/devices/pair-code')).code)}catch(e){setError(e.message)}}}>Create pairing code</button>
    {code&&<input readOnly aria-label="Pairing code" value={code}/>}
    <p>For troubleshooting only. Run <code>py -3.12 integration/setup.py pair --server {location.origin}</code>.</p>
   </details>
  </section>

  {/* Panel 2: Authorised devices list with manual refresh and per-device revocation */}
  <section className="panel">
   <div className="comparehead">
    <CardHeading icon="activity" title="Authorised devices"/>
    <button className="secondary" onClick={reload}>Refresh</button>
   </div>
   <p>Authorised is not the same as verified usage. Check Receipts after sending a real request.</p>
   {/* Show empty state text if no devices are currently authorised */}
   {!devices.length&&<p>No authorised devices yet.</p>}
   {/* Render each authorised device with its label, token expiration timestamp, and Revoke button */}
   {devices.map(d=>(
    <div className="memberrow" key={d.id}>
     <div>
      <b>{d.label}</b>
      <small>Expires {new Date(d.expires*1000).toLocaleString()}</small>
     </div>
     <button className="secondary" onClick={()=>revoke(d)}>Revoke</button>
    </div>
   ))}
  </section>
 </>
 )
}
