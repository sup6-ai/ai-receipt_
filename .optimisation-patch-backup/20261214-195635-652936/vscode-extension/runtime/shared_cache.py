"""Account-approved team publication and native hook answer reuse."""
import re
from analysis_rules import fingerprint
from client import request, load
from features import SECRET


def eligible(prompt, cfg, context):
    return bool(cfg.get('matching_consent') and isinstance(prompt, str)
                and prompt.strip() and not SECRET.search(prompt)
                and isinstance(context, str)
                and re.fullmatch(r'[a-zA-Z0-9._/-]{1,120}', context))


def payload(prompt, context):
    return dict(fingerprint=fingerprint(prompt), context=context, consent=True)


def _lookup(path, prompt, cfg, context):
    if not eligible(prompt, cfg, context):
        return None
    try:
        r = request(path, payload(prompt, context), cfg)
        answer = r.get('answer')
        return answer if r.get('hit') and isinstance(answer, str) and answer.strip() else None
    except Exception:
        return None


def lookup(prompt, cfg, context):
    return _lookup('/api/sdk/reuse', prompt, cfg, context)


def confirm(prompt, cfg, context):
    # Re-read current pairing before accepting a previously displayed answer.
    try:
        current = load()
        if (current.get('url'), current.get('token')) != (cfg.get('url'), cfg.get('token')):
            return None
        if not current.get('matching_consent'):
            return None
    except Exception:
        return None
    return _lookup('/api/sdk/reuse/accept', prompt, current, context)


def review_reuse(prompt, answer):
    from hook import popup
    choice = popup([{'kind': 'exact_response_cache',
                     'reason': 'An approved team answer was found. Review it before reuse.'}],
                   original=prompt, answer=answer, execute_reuse=True)
    return choice.get('status') == 'accepted_manual'


def review_publication(prompt, answer, hours):
    import tkinter as tk
    from tkinter import ttk
    root = tk.Tk()
    root.title('AI Receipt — Approve team sharing')
    root.geometry('600x500')
    root.attributes('-topmost', True)
    approved = False
    ttk.Label(root, text=f'Share this exact answer with your team for {hours} hours?', wraplength=550).pack(padx=12, pady=12)
    ttk.Label(root, text='Approve only if non-confidential, standalone, accurate without conversation or repository context, and safe for every authorised team member.', wraplength=550).pack(padx=12, pady=6)
    frame = ttk.Frame(root); frame.pack(fill='both', expand=True, padx=12, pady=8)
    text = tk.Text(frame, wrap='word')
    scroll = ttk.Scrollbar(frame, orient='vertical', command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right', fill='y'); text.pack(side='left', fill='both', expand=True)
    text.insert('1.0', 'Prompt:\n' + prompt + '\n\nAnswer:\n' + answer)
    text.configure(state='disabled')
    def close(value):
        nonlocal approved
        approved = value
        root.destroy()
    buttons = ttk.Frame(root); buttons.pack(pady=12)
    ttk.Button(buttons, text='Do not share', command=lambda: close(False)).pack(side='left', padx=8)
    ttk.Button(buttons, text='Approve sharing', command=lambda: close(True)).pack(side='left', padx=8)
    root.protocol('WM_DELETE_WINDOW', lambda: close(False))
    root.mainloop()
    return approved


def publish(prompt, answer, cfg, context, hours, review=None, endpoint='/api/sdk/publish'):
    if not eligible(prompt, cfg, context) or not isinstance(answer, str) or not answer.strip() or len(answer) > 16000 or SECRET.search(answer):
        return False
    if type(hours) is not int or not 1 <= hours <= 720:
        raise ValueError('Choose a publication lifetime of 1–720 hours')
    if (review or review_publication)(prompt, answer, hours) is not True:
        return False
    current = load()
    if (current.get('url'), current.get('token')) != (cfg.get('url'), cfg.get('token')) or not current.get('matching_consent'):
        return False
    data = payload(prompt, context)
    data.update(answer=answer, lifetime_hours=hours)
    return bool(request(endpoint, data, current).get('id'))


# Only account-approved, standalone answers use this namespace. It is not
# a wildcard for repo-specific or conversational context.
NATIVE_CONTEXT = 'copilot-reviewed-standalone-v1'
NATIVE_SHARE_HOURS = 168  # same seven-day retention as the original local cache

def native_eligible(prompt, cfg, event):
    return bool(eligible(prompt, cfg, NATIVE_CONTEXT) and cfg.get('cache_enabled')
                and cfg.get('auto_share_answers') is True
                and len(prompt) <= 1200
                and not re.search(r'\b(previous|above|conversation|history|attached|this file|this repo|my file|my repo|our repo|our project|current workspace|current file|my account|our company)\b', prompt, re.I)
                and not any(event.get(k) for k in ('attachments', 'references', 'files',
                    'agent_id', 'agentId', 'parent_agent_id', 'parentAgentId')) )

def native_lookup(prompt, cfg, event):
    if not native_eligible(prompt, cfg, event):
        return None
    return _lookup('/api/hooks/reuse', prompt, cfg, NATIVE_CONTEXT)

def native_confirm(prompt, cfg, event):
    if not native_eligible(prompt, cfg, event):
        return None
    try:
        current = load()
        if not same_pairing(cfg, current):
            return None
        if not native_eligible(prompt, current, event):
            return None
    except Exception:
        return None
    return _lookup('/api/hooks/reuse/accept', prompt, current, NATIVE_CONTEXT)

def native_publish(prompt, answer, cfg, event, review=None):
    if not native_eligible(prompt, cfg, event) or cfg.get('auto_share_answers') is not True:
        return False
    # An explicitly accepted account-level policy replaces per-answer review.
    # The same authenticated pairing must still be active at publication time.
    if not isinstance(answer, str) or not answer.strip() or len(answer) > 16000 or SECRET.search(answer):
        return False
    if review is not None and review(prompt, answer, NATIVE_SHARE_HOURS) is not True:
        return False
    current = load()
    if not same_pairing(cfg, current) or current.get('auto_share_answers') is not True or not native_eligible(prompt, current, event):
        return False
    data = payload(prompt, NATIVE_CONTEXT)
    data.update(answer=answer, lifetime_hours=NATIVE_SHARE_HOURS)
    return bool(request('/api/hooks/publish', data, current, timeout=8).get('id'))


def same_pairing(a, b):
    """Do not use an answer after disconnect/account switch, even on the same email."""
    def identity(c):
        user = c.get('user') or {}
        return (c.get('url'), c.get('token'), user.get('org_id'), user.get('id'))
    return bool(a.get('token') and identity(a) == identity(b))


# Private automatic capture is separate from organisation sharing approval.
def private_eligible(prompt, cfg, event):
    return bool(cfg.get('token') and cfg.get('private_reuse_enabled', True) and isinstance(prompt, str) and prompt.strip()
                and not SECRET.search(prompt) and not any(event.get(k) for k in
                    ('attachments', 'references', 'files', 'agent_id', 'agentId', 'parent_agent_id', 'parentAgentId')))

def private_lookup(prompt, cfg, event, accept=False):
    if not private_eligible(prompt, cfg, event): return None
    try:
        current = load()
        if not same_pairing(cfg, current): return None
        route = '/api/hooks/private/reuse' + ('/accept' if accept else '')
        r = request(route, {'fingerprint': fingerprint(prompt)}, current, timeout=5)
        answer = r.get('answer')
        return answer if r.get('hit') and isinstance(answer, str) and answer.strip() else None
    except Exception:
        return None

def private_publish(prompt, answer, cfg, event):
    if not private_eligible(prompt, cfg, event) or not isinstance(answer, str) or not answer.strip() or SECRET.search(answer): return False
    current = load()
    if not same_pairing(cfg, current): return False
    return bool(request('/api/hooks/private/publish', {'fingerprint': fingerprint(prompt), 'answer': answer}, current, timeout=8).get('id'))
