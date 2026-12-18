import React,{useEffect,useState} from 'react';
import {api} from '../api';

export function desktopLink(){
 const params=new URLSearchParams(location.hash.slice(1));
 const id=params.get('desktop'),proof=params.get('proof');
 return /^[0-9a-f-]{36}$/.test(id||'')&&/^[A-Za-z0-9_-]{43}$/.test(proof||'')?{id,proof}:null;
}
export default function DesktopApproval({link,user,onDone,onLogout}){
 const [review,setReview]=useState(null),[error,setError]=useState(''),[done,setDone]=useState(''),[busy,setBusy]=useState(false);
 const call=action=>api(`/api/desktop/${link.id}/${action}`,{method:'POST',body:JSON.stringify({proof:link.proof})});
 useEffect(()=>{let active=true;call('review').then(r=>active&&setReview(r)).catch(e=>{if(active)setError(e.message)});return()=>{active=false}},[link.id]);
 async function decide(action){setBusy(true);setError('');try{await call(action);setDone(action);history.replaceState({},'',location.pathname+location.search)}catch(e){setError(e.message)}finally{setBusy(false)}}
 return <div className="auth"><section className="panel authcard"><div className="brand"><span className="mark">R</span> AI Receipt</div><h1>{done==='approve'?'Device approved':done?'Connection declined':'Connect this device'}</h1>
 {done?<><p>Return to AI Receipt Setup. {done==='approve'?'Choose which installed AI tools to connect.':'No device access was granted.'}</p><button className="primary" onClick={onDone}>Return to dashboard</button></>:<><p>Only approve a connection you just started on your own computer.</p><p>Signed in as <b>{user.name}</b> ({user.email})<br/>{user.organisation}</p><button className="secondary" disabled={busy} onClick={onLogout}>Use another account</button>{review&&<><p>Device: <b>{review.label}</b></p><p>Check that this value matches the one in AI Receipt Setup:</p><h2 style={{letterSpacing:'.14em'}}>{review.verification}</h2><p>Approving allows this device to send usage metadata and use enabled optimisation services for your account. Local content permissions are selected separately.</p><div className="formrow"><button className="primary" disabled={busy} onClick={()=>decide('approve')}>Approve connection</button><button className="secondary" disabled={busy} onClick={()=>decide('decline')}>Decline</button></div></>}{!review&&!error&&<p>Checking request…</p>}{error&&<p role="alert" className="alert">{error}</p>}<button className="secondary" onClick={onDone}>Return to dashboard without connecting</button></>}
 </section></div>
}
