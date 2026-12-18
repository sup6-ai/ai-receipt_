import React, { useState, useEffect } from 'react';
import { api } from '../api';
import { CardHeading } from './OverviewVisuals';

const localLink = (action, device) => `aireceipt://${action}?${new URLSearchParams({server: window.location.origin, ...(device ? {device} : {})})}`;

export default function Devices() {
  const [devices, setDevices] = useState(null);
  const [email, setEmail] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [cleanup, setCleanup] = useState('');
  useEffect(() => {
    let active = true, timer;
    async function refresh() {
      try {
        const [list, me] = await Promise.all([api('/api/devices'), api('/api/me')]);
        if (active) { setDevices(list); setEmail(me.email || ''); }
      } catch (err) {
        if (active) { setError(err.message); setDevices(null); setEmail(''); }
      } finally { if (active) timer = setTimeout(refresh, 5000); }
    }
    refresh();
    return () => { active = false; clearTimeout(timer); };
  }, []);

  async function disconnect(device) {
    if (!window.confirm(`Disconnect ${device.label} from ${email || 'this account'}?`)) return;
    setBusy(true); setError(''); setNotice(''); setCleanup('');
    try {
      await api('/api/devices/' + encodeURIComponent(device.id), { method: 'DELETE' });
      setDevices(list => list?.filter(item => item.id !== device.id) ?? null);
      const link = localLink('disconnect', device.id);
      setCleanup(link);
      setNotice('Device access revoked. Local settings are restored by the setup helper when available.');
      // Some browsers require another explicit click to launch an external protocol.
      window.location.href = link;
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }

  return <section className="panel connect-panel">
    <div className="comparehead">
      <CardHeading icon="usage" title="AI tools" />
      <a className="primary" href={localLink('connect')} onClick={() => {setError(''); setNotice('Choose your installed AI tools in AI Receipt Setup.');}}>Connect</a>
    </div>
    {email && <p>Signed in as <b>{email}</b></p>}
    <p>Choose your installed AI tools in the local setup.</p>
    <details><summary>First-time setup or update</summary>
      <p>Install the local integration once on this computer, then use Connect above. No terminal or Docker required on client computers. Windows source installer requires Python 3.12.</p>
      <a className="secondary" href="/api/desktop/setup.zip" download>Download AI Receipt Setup</a>
      <p>Extract the ZIP and double-click Install-AI-Receipt.vbs. Approve the account in your browser. If an older setup is active, disconnect it before upgrading.</p>
    </details>
    {error && <p role="alert" className="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {cleanup && <a className="secondary" href={cleanup}>Finish local disconnect</a>}
    {devices === null ? <p>Checking devices…</p> : devices.length === 0 && <p>No authorised devices.</p>}
    {devices?.map(device => <div className="memberrow" key={device.id}>
      <div><b>{device.label}</b><small>Authorised account: {email || 'Unavailable'}</small><small>Authorised until {new Date(device.expires * 1000).toLocaleString()}</small></div>
      <button className="secondary" disabled={busy} onClick={() => disconnect(device)}>Disconnect</button>
    </div>)}
  </section>;
}
