/**
 * File: frontend/src/components/DesktopApproval.jsx
 * Purpose in project: Implements the browser-based device approval flow when a user launches
 *   "Connect" from the AI Receipt desktop setup helper.
 * Responsibilities:
 *   - Parses and validates the one-time desktop connection `id` (UUID) and `proof` token from the URL hash.
 *   - Fetches the pending device label and verification code from `/api/desktop/:id/review`.
 *   - Lets the signed-in user confirm the verification code and either approve or decline the device,
 *     or switch accounts if signed into the wrong profile.
 */

// Import React and hooks for loading the review request (`useEffect`) and tracking UI state (`useState`).
import React,{useEffect,useState} from 'react';
// Import the shared API wrapper for making authenticated requests to the backend.
import {api} from '../api';

// Helper exported for App.jsx to extract and validate desktop approval parameters from `location.hash`.
export function desktopLink(){
 // Parse key-value parameters from the URL fragment (stripping the leading '#').
 const params=new URLSearchParams(location.hash.slice(1));
 // Read the pending desktop request UUID and cryptographic proof secret from the hash parameters.
 const id=params.get('desktop'),proof=params.get('proof');
 // Return `{id, proof}` only if `id` is a 36-char lowercase hex UUID and `proof` is a 43-char base64url token.
 return /^[0-9a-f-]{36}$/.test(id||'')&&/^[A-Za-z0-9_-]{43}$/.test(proof||'')?{id,proof}:null;
}

// Component rendering the desktop device verification and approval card.
export default function DesktopApproval({link,user,onDone,onLogout}){
 // Track the fetched device review details, API error message, completed decision ('approve'|'decline'), and in-flight submit lock.
 const [review,setReview]=useState(null),[error,setError]=useState(''),[done,setDone]=useState(''),[busy,setBusy]=useState(false);
 // Convenience helper that POSTs the cryptographic `proof` to a desktop approval sub-endpoint (`review`, `approve`, or `decline`).
 const call=action=>api(`/api/desktop/${link.id}/${action}`,{method:'POST',body:JSON.stringify({proof:link.proof})});
 // Fetch the pending device label and verification code whenever `link.id` changes.
 useEffect(()=>{
  // Guard flag so state is not updated if the component unmounts before the request resolves.
  let active=true;
  // Call `/review` and store the returned device details if still mounted; otherwise capture any error message.
  call('review').then(r=>active&&setReview(r)).catch(e=>{if(active)setError(e.message)});
  // Cleanup marks this effect instance inactive on unmount or `link.id` change.
  return()=>{active=false}
 },[link.id]);
 // Submits the user's approval or decline decision to the backend and clears the sensitive hash fragment from the URL.
 async function decide(action){
  // Disable buttons while the decision request is in flight and clear any previous error.
  setBusy(true);setError('');
  try{
   // POST the user's chosen action ('approve' or 'decline') with the proof token.
   await call(action);
   // Record the completed action so the UI transitions to the confirmation screen.
   setDone(action);
   // Remove the `#desktop=...&proof=...` fragment from browser history without reloading the page.
   history.replaceState({},'',location.pathname+location.search)
  }catch(e){
   // Display the backend error message if approval/decline failed or expired.
   setError(e.message)
  }finally{
   // Re-enable action buttons once the request settles.
   setBusy(false)
  }
 }
 // Render the centered authentication-style approval card showing either the completion screen or the verification prompt.
 return (
 <div className="auth">
  <section className="panel authcard">
   {/* Application brand mark and title */}
   <div className="brand"><span className="mark">R</span> AI Receipt</div>
   {/* Dynamic heading reflecting whether the user approved, declined, or is still reviewing */}
   <h1>{done==='approve'?'Device approved':done?'Connection declined':'Connect this device'}</h1>
   {/* Show completion instructions after a decision, or the verification/approval controls before deciding */}
   {done?(
    <>
     {/* Tell the user what to do next in the desktop setup window */}
     <p>Return to AI Receipt Setup. {done==='approve'?'Choose which installed AI tools to connect.':'No device access was granted.'}</p>
     {/* Navigate back to the main web dashboard */}
     <button className="primary" onClick={onDone}>Return to dashboard</button>
    </>
   ):(
    <>
     {/* Security warning against approving unexpected connection prompts */}
     <p>Only approve a connection you just started on your own computer.</p>
     {/* Show which user account and organisation will own this device token */}
     <p>Signed in as <b>{user.name}</b> ({user.email})<br/>{user.organisation}</p>
     {/* Allow switching accounts before approving if signed into the wrong profile */}
     <button className="secondary" disabled={busy} onClick={onLogout}>Use another account</button>
     {/* Once the review payload loads, display the device label, verification code, and Approve/Decline buttons */}
     {review&&(
      <>
       {/* Show the hostname/label reported by the desktop setup utility */}
       <p>Device: <b>{review.label}</b></p>
       {/* Prompt the user to visually match the short code displayed by the desktop helper */}
       <p>Check that this value matches the one in AI Receipt Setup:</p>
       {/* Wide-spaced verification code for clear visual comparison */}
       <h2 style={{letterSpacing:'.14em'}}>{review.verification}</h2>
       {/* Clarify that approving grants metadata/optimisation access while prompt-content permissions remain separate */}
       <p>Approving allows this device to send usage metadata and use enabled optimisation services for your account. Local content permissions are selected separately.</p>
       {/* Primary Approve and secondary Decline action buttons */}
       <div className="formrow">
        <button className="primary" disabled={busy} onClick={()=>decide('approve')}>Approve connection</button>
        <button className="secondary" disabled={busy} onClick={()=>decide('decline')}>Decline</button>
       </div>
      </>
     )}
     {/* Loading indicator while waiting for the initial `/review` response */}
     {!review&&!error&&<p>Checking request…</p>}
     {/* Accessible error banner if the link is invalid, expired, or rejected */}
     {error&&<p role="alert" className="alert">{error}</p>}
     {/* Escape hatch to cancel out to the dashboard without approving or declining */}
     <button className="secondary" onClick={onDone}>Return to dashboard without connecting</button>
    </>
   )}
  </section>
 </div>
 )
}
