"""Shared prompt hooks; local review popup and metadata only. Always fail open on integration errors."""
import json,sys,os,hashlib
from pathlib import Path
from datetime import datetime
from client import load,request
from features import features,redact,matching_metadata
from compression_client import caveman_proposal
from analysis_rules import fingerprint, token_estimate
from uuid import uuid4
import auto_cache
import native_execution
import shared_cache
from workspace_context import propose as repository_proposal

def rewrite_transformed(original, transformed, proposal):
    if not isinstance(transformed,str) or not proposal or proposal==original or not original:return None
    if transformed==original:return proposal
    # Only replace a unique verbatim prompt, with unambiguous line boundaries.
    if transformed.count(original)!=1:return None
    start=transformed.index(original);end=start+len(original)
    if (start and transformed[start-1] not in "\n\r") or (end<len(transformed) and transformed[end] not in "\n\r"):return None
    return transformed[:start]+proposal+transformed[end:]

def switch_codex_model(thread_id, turn_id, model):
    """Request a change to this running turn over the local daemon connection."""
    import shutil
    import subprocess
    import threading

    exe = shutil.which('codex')
    if not exe and os.name == 'nt':
        installs = (Path.home()/'.vscode/extensions').glob('openai.chatgpt-*/bin/windows-x86_64/codex.exe')
        exe = max(installs, key=lambda path: path.stat().st_mtime, default=None)
    if not exe or not all(isinstance(value, str) and value for value in (thread_id, turn_id, model)):
        return False
    try:
        with subprocess.Popen([str(exe), 'app-server', 'proxy'], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                              encoding='utf-8', creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as proc:
            timer = threading.Timer(5, proc.kill)
            timer.start()
            try:
                def rpc(number, method, params):
                    print(json.dumps(dict(id=number, method=method, params=params)), file=proc.stdin, flush=True)
                    for line in proc.stdout:
                        reply = json.loads(line)
                        if reply.get('id') == number:
                            return reply.get('result')
                if rpc(1, 'initialize', dict(clientInfo=dict(name='ai_receipt',version='1'),
                                              capabilities=dict(experimentalApi=True))) is None:
                    return False
                print(json.dumps(dict(method='initialized')), file=proc.stdin, flush=True)
                result = rpc(2, 'turn/settings/update', dict(threadId=thread_id, turnId=turn_id, model=model))
                return isinstance(result, dict) and result.get('status') == 'applied'
            finally:
                timer.cancel()
                proc.kill()
    except (OSError, ValueError):
        return False


def popup(items, original=None, proposal=None, answer=None, legacy=False,
          tool=False, currency=None, transform=False, timeout_ms=None, execute_model=False, validate_reuse=None, execute_reuse=False, switch_model=None):
    """Show one selected finding at a time; keep the existing decision contract."""
    import tkinter as tk
    from tkinter import ttk

    if not items:
        return {'status': 'rejected', 'kind': None}

    BG, CARD, BORDER = '#f3f6f8', '#ffffff', '#dce5ea'
    TEAL, SOFT = '#12665e', '#e6f2ec'
    INK, MUTED = '#172a3c', '#526779'
    WARN_BG, WARN_FG = '#fff5e6', '#894b00'
    root = tk.Tk()
    root.title('AI Receipt')
    root.configure(bg=BG)
    root.attributes('-topmost', True)
    root.resizable(False, False)
    choice = {'status': 'rejected', 'kind': None}
    selected = tk.IntVar(master=root, value=0)
    closed = False
    cache_kinds = ('exact_response_cache', 'semantic_response_cache')
    rewrite_kinds = ('prompt_compression', 'redaction', 'repository_context')

    def fmt_cost(value, code=None):
        if value is None:
            return 'Unknown'
        amount = value if code else value * currency if currency else value
        symbol = '₹' if (code == 'INR' if code else bool(currency)) else '$'
        if amount and abs(amount) < 0.00000001:
            return f'{symbol}{amount:.3g}'
        return symbol + f'{amount:.8f}'.rstrip('0').rstrip('.')

    def fmt_tokens(value):
        return 'Unknown' if value is None else f'{value:,}'

    def label(parent, text, size=10, bold=False, bg=CARD, fg=INK, **kwargs):
        return tk.Label(parent, text=text, bg=bg, fg=fg,
                        font=('Segoe UI', size, 'bold' if bold else 'normal'),
                        justify='left', anchor='w', **kwargs)

    def close(status):
        nonlocal closed
        if closed:
            return
        closed = True
        item = items[selected.get()]
        k = item['kind']
        selected_proposal=item.get('local_proposal',proposal)
        final_status = status
        copied = None
        if status == 'accepted_manual':
            if k == 'model_switch':
                model = (item.get('comparison') or {}).get('after', {}).get('model')
                if switch_model:
                    if not switch_model(model):
                        closed = False
                        error.configure(text='Codex could not confirm the switch. Choose the model manually or dismiss.')
                        return
                elif not execute_model:
                    copied = model
            elif k in rewrite_kinds and selected_proposal:
                copied = None if transform and item.get("can_transform",True) else selected_proposal
            elif k in cache_kinds and answer:
                if validate_reuse is not None and not validate_reuse():
                    choice.update(status='rejected', kind=k)
                    root.destroy()
                    return
                copied = None if execute_reuse else answer
                final_status = 'accepted_local_reuse' if legacy else 'accepted_manual'

            if tool and k == 'redundant_tool':
                final_status = 'accepted_block_requested'
            elif legacy and not transform and k in rewrite_kinds and k != 'prompt_compression' and selected_proposal:
                final_status = 'accepted_block_requested'
            elif legacy and k in cache_kinds and answer:
                final_status = 'accepted_block_requested'
            elif transform and k in rewrite_kinds and item.get("can_transform",True):
                final_status = 'accepted_transform_requested'

            if copied:
                try:
                    root.clipboard_clear()
                    root.clipboard_append(str(copied))
                    root.update_idletasks()
                except tk.TclError:
                    closed = False
                    error.configure(text='Could not copy to clipboard. Try again or dismiss.')
                    return
        choice.update(status=final_status, kind=k)
        root.destroy()

    outer = tk.Frame(root, bg=BG, padx=18, pady=16)
    outer.pack(fill='both', expand=True)
    header = tk.Frame(outer, bg=BG)
    header.pack(fill='x', pady=(0, 12))
    label(header, 'AR', 13, True, TEAL, CARD, padx=10, pady=8).pack(side='left')
    title_col = tk.Frame(header, bg=BG)
    title_col.pack(side='left', padx=10)
    label(title_col, 'AI Receipt', 15, True, BG).pack(anchor='w')
    label(title_col, 'Optimisation opportunity', 9, False, BG, MUTED).pack(anchor='w')

    names = {'model_switch': 'Model recommendation',
             'prompt_compression': 'Prompt compression',
             'redaction': 'Sensitive data review',
             'repository_context':'Repository navigation hints',
             'exact_repetition': 'Exact prompt match',
             'semantic_similarity': 'Similar prompt candidate',
             'exact_response_cache': 'Previous answer found',
             'semantic_response_cache': 'Review similar answer',
             'redundant_tool': 'Repeated tool operation'}
    def name(item):
        return names.get(item['kind'], item['kind'].replace('_', ' ').capitalize())

    if len(items) > 1:
        label(outer, 'Choose an optimisation', 9, True, BG, MUTED).pack(fill='x')
        selector = ttk.Combobox(outer, state='readonly',
                                values=[f'{i+1}. {name(item)}' for i, item in enumerate(items)])
        selector.current(0)
        selector.pack(fill='x', pady=(3, 10))
    body = tk.Frame(outer, bg=CARD, padx=14, pady=12,
                    highlightbackground=BORDER, highlightthickness=1)
    body.pack(fill='both', expand=True)
    error = label(outer, '', 9, False, BG, WARN_FG, wraplength=440)
    error.pack(fill='x')
    buttons = tk.Frame(outer, bg=BG)
    buttons.pack(fill='x', pady=(8, 6))
    buttons.columnconfigure(0, weight=1, uniform='actions')
    buttons.columnconfigure(1, weight=1, uniform='actions')
    acc = tk.Button(buttons, command=lambda: close('accepted_manual'),
                    bg=TEAL, fg=CARD, activebackground='#0e524b', activeforeground=CARD,
                    font=('Segoe UI', 10, 'bold'), relief='flat', pady=9, cursor='hand2')
    acc.grid(row=0, column=0, sticky='ew', padx=(0, 5))
    rej = tk.Button(buttons, command=lambda: close('rejected'),
                    bg=CARD, fg=INK, activebackground=BG, font=('Segoe UI', 10),
                    relief='flat', pady=9, cursor='hand2', highlightthickness=1,
                    highlightbackground=BORDER)
    rej.grid(row=0, column=1, sticky='ew', padx=(5, 0))
    label(outer, 'Estimates only. No savings recorded until independently verified.',
          9, False, BG, MUTED, wraplength=440).pack(fill='x')

    def render():
        for child in body.winfo_children():
            child.destroy()
        error.configure(text='')
        item = items[selected.get()]
        k = item['kind']
        reason = str(item.get('reason') or '')
        test = 'TEST ONLY' in reason.upper()
        comparison = item.get('comparison') or {}
        before = comparison.get('before') or {}
        after = comparison.get('after') or {}
        is_model = k == 'model_switch'
        is_compression = k == 'prompt_compression'
        selected_proposal = item.get('local_proposal', proposal)
        if test:
            label(body, 'TEST MODE  •  Simulated prices and availability', 9, True,
                  WARN_BG, WARN_FG, padx=7, pady=5, wraplength=410).pack(fill='x', pady=(0, 8))
        label(body, 'Cheaper model available' if is_model else name(item), 13, True).pack(fill='x')
        if not is_model or not test:
            label(body, reason, 9, False, CARD, MUTED, wraplength=420).pack(fill='x', pady=(5, 8))
        else:
            label(body, 'A lower-cost model qualifies under the test routing policy.',
                  9, False, CARD, MUTED, wraplength=420).pack(fill='x', pady=(5, 8))

        if comparison and k not in cache_kinds:
            pair = tk.Frame(body, bg=CARD)
            pair.pack(fill='x', pady=(3, 8))
            pair.columnconfigure(0, weight=1, uniform='pair')
            pair.columnconfigure(1, weight=1, uniform='pair')
            for idx, (data, heading, bg, edge) in enumerate((
                    (before, 'CURRENT MODEL' if is_model else 'ORIGINAL PROMPT' if is_compression else 'BEFORE', BG, BORDER),
                    (after, 'RECOMMENDED MODEL' if is_model else 'OPTIMISED PROMPT' if is_compression else 'AFTER', SOFT, TEAL))):
                panel = tk.Frame(pair, bg=bg, padx=10, pady=9,
                                 highlightbackground=edge, highlightthickness=1)
                panel.grid(row=0, column=idx, sticky='nsew', padx=(0, 4) if idx == 0 else (4, 0))
                label(panel, heading, 8, True, bg, TEAL if idx else MUTED).pack(fill='x')
                if is_model:
                    label(panel, str(data.get('model') or 'Unknown'), 11, True,
                          bg, INK, wraplength=176).pack(fill='x', pady=(4, 3))
                if is_compression:
                    # Preview shown locally; consented compression runs on the backend.
                    prompt_text = (selected_proposal if idx else original) or ''
                    preview_row = tk.Frame(panel, bg=bg)
                    preview_row.pack(fill='x', pady=(5, 4))
                    preview_box = tk.Text(preview_row, height=5, width=18, wrap='word',
                                          bg=bg, fg=INK, font=('Segoe UI', 9), relief='flat',
                                          padx=3, pady=3)
                    scrollbar = ttk.Scrollbar(preview_row, orient='vertical', command=preview_box.yview)
                    preview_box.configure(yscrollcommand=scrollbar.set)
                    scrollbar.pack(side='right', fill='y')
                    preview_box.pack(side='left', fill='both', expand=True)
                    preview_box.insert('1.0', prompt_text)
                    preview_box.configure(state='disabled')
                    label(panel, f"{fmt_tokens(data.get('input'))} tokens", 15, True,
                          bg, TEAL if idx else INK).pack(fill='x', pady=(4, 0))
                    label(panel, 'Estimated input tokens', 8, False, bg, MUTED).pack(fill='x')
                label(panel, fmt_cost(data.get('amount'), comparison.get('currency')) if 'amount' in data else fmt_cost(data.get('usd')), 12, True, bg).pack(fill='x', pady=(4, 1))
                label(panel, 'Estimated input cost', 8, False, bg, MUTED).pack(fill='x')
                if not is_compression:
                    label(panel, f"{fmt_tokens(data.get('input'))} input tokens (est.)", 9,
                          False, bg, MUTED, wraplength=176).pack(fill='x', pady=(4, 0))
            savings = tk.Frame(body, bg=SOFT, padx=10, pady=9)
            savings.pack(fill='x')
            pct = comparison.get('potential_cost_percent')
            pct_text = 'Unknown' if pct is None else f'{pct:g}%'
            if is_compression:
                bt, at = before.get('input'), after.get('input')
                valid = (isinstance(bt, int) and isinstance(at, int) and bt > 0 and 0 <= at <= bt)
                if valid:
                    saved = bt - at
                    token_pct = 100 * saved / bt
                    label(savings, f'{token_pct:.2f}'.rstrip('0').rstrip('.') + '% token reduction',
                          18, True, SOFT, TEAL).pack(fill='x')
                    label(savings, f'{saved:,} estimated input tokens saved',
                          10, True, SOFT, TEAL).pack(fill='x')
                    bar = ttk.Progressbar(savings, maximum=100, value=token_pct, mode='determinate')
                    bar.pack(fill='x', pady=(5, 4))
                else:
                    label(savings, 'Token reduction unavailable', 13, True, SOFT, TEAL).pack(fill='x')
                label(savings, 'Estimated input cost reduction: ' + pct_text,
                      10, False, SOFT, INK).pack(fill='x')
            else:
                label(savings, pct_text, 21, True, SOFT, TEAL).pack(fill='x')
                label(savings, 'Estimated input cost reduction', 9, True, SOFT, TEAL).pack(fill='x')
            label(savings, 'Potential savings: ' + (fmt_cost(comparison.get('potential_cost_saved'), comparison.get('currency')) if 'potential_cost_saved' in comparison else fmt_cost(comparison.get('potential_usd_saved'))),
                  10, False, SOFT, INK, wraplength=400).pack(fill='x', pady=(4, 0))
            carbon = comparison.get('potential_co2_g_saved')
            label(savings, 'CO₂ savings: ' + ('Unknown' if carbon is None else f'{carbon:.6g} g'),
                  9, False, SOFT, MUTED).pack(fill='x')
            if is_compression:
                model_name = before.get('model') or 'Unknown'
                label(body, 'Model: ' + str(model_name), 9, False, CARD, MUTED,
                      wraplength=420).pack(fill='x', pady=(5, 0))
                if before.get('usd') is None or after.get('usd') is None:
                    label(body, 'Cost unavailable: model or pricing information missing.',
                          9, False, CARD, MUTED, wraplength=420).pack(fill='x')
            label(body, 'Output tokens and output cost are not predicted.', 9, False,
                  CARD, MUTED, wraplength=420).pack(fill='x', pady=(6, 0))
        if is_model:
            label(body, ('Accept to switch the model for this Codex turn.' if switch_model else 'Accepting selects this model for the SDK-owned request.' if execute_model else 'Manual switch required. Accepting copies the model name when available; it does not change your AI provider model.'), 9, False, WARN_BG, WARN_FG,
                  wraplength=400, padx=8, pady=6).pack(fill='x', pady=(8, 0))
            if test:
                label(body, 'No provider request or actual savings in this test.', 8, False,
                      CARD, MUTED, wraplength=420).pack(fill='x', pady=(5, 0))
            accept = 'Accept & switch model' if switch_model else 'Run recommended model' if execute_model else ('Copy model & accept' if after.get('model') else 'Accept recommendation')
            reject = 'Keep current model'
        else:
            selected_proposal=item.get('local_proposal',proposal)
            preview = answer if k in cache_kinds else selected_proposal if k in rewrite_kinds and selected_proposal != original else None
            if preview and not (is_compression and comparison):
                label(
                    body,
                    'Previous answer — review before using'
                    if k in cache_kinds else 'Review before using',
                    9, True
                ).pack(fill='x', pady=(8, 3))

                answer_frame = tk.Frame(body, bg=BG)
                answer_frame.pack(fill='both', expand=True)

                answer_box = tk.Text(
                    answer_frame,
                    height=12,
                    width=50,
                    wrap='word',
                    bg=BG,
                    fg=INK,
                    font=('Segoe UI', 10),
                    relief='flat',
                    padx=8,
                    pady=6
                )

                answer_scroll = ttk.Scrollbar(
                    answer_frame,
                    orient='vertical',
                    command=answer_box.yview
                )

                answer_box.configure(yscrollcommand=answer_scroll.set)

                answer_scroll.pack(side='right', fill='y')
                answer_box.pack(side='left', fill='both', expand=True)

                answer_box.insert('1.0', preview)
                answer_box.configure(state='disabled')
            if k in cache_kinds and answer:
                label(body, 'Review freshness, context and changed requirements before using this saved answer.', 9, False, CARD, MUTED, wraplength=420).pack(fill='x', pady=(4, 0))
                label(body, 'Requests cancellation. Your AI tool may still run the model.' if legacy else 'Copy only — this harness may still call the model', 10, True, CARD, TEAL, wraplength=420).pack(fill='x', pady=(8, 0))
                accept = 'Accept & reuse' if legacy or execute_reuse else 'Copy cached answer'
            elif k in ('exact_repetition','semantic_similarity'):
                accept = 'Acknowledge match'
            elif tool and k == 'redundant_tool':
                accept = 'Accept & stop tool'
            elif legacy and not transform and k in rewrite_kinds and not is_compression and preview:
                accept = 'Copy & stop request'
            elif transform and k in rewrite_kinds and item.get("can_transform",True):
                accept = 'Accept & rewrite'
            elif is_compression and preview:
                if not comparison:
                    label(body, f'{token_estimate(selected_proposal):,} estimated input tokens',
                          9, True, CARD, TEAL).pack(fill='x', pady=(4, 0))
                label(body, 'Copy the compressed prompt for a future request. This request continues.',
                      9, False, CARD, MUTED, wraplength=420).pack(fill='x', pady=(4, 0))
                accept = 'Copy compressed prompt'
            elif preview:
                accept = 'Copy & accept'
            else:
                accept = 'Accept recommendation'
            reject = 'Reject' if k in cache_kinds and len(items)==1 else 'Continue with original'
        acc.configure(text=accept)
        rej.configure(text=reject)
        root.update_idletasks()
        width = min(500, root.winfo_screenwidth() - 32)
        height = root.winfo_reqheight()
        x = max(0, root.winfo_screenwidth() - width - 24)
        y = max(0, root.winfo_screenheight() - height - 64)
        root.geometry(f'{width}x{height}+{x}+{y}')

    if len(items) > 1:
        def select_finding(_event):
            selected.set(selector.current())
            render()
        selector.bind('<<ComboboxSelected>>', select_finding)
    render()
    root.protocol('WM_DELETE_WINDOW', lambda: close('rejected'))
    # The popup closes only after an option is selected or the X button is used.
    # timeout_ms is retained for call-site compatibility but does not auto-close the popup.
    root.mainloop()
    return choice

def confirm_private(config, payload, prompt, answer):
    try:
        current = load()
        if not shared_cache.same_pairing(config, current):
            return False
        me = request('/api/me', config=current, timeout=5)
        if me.get('id') != current['user']['id'] or me.get('org_id') != current['user'].get('org_id'):
            return False
        return auto_cache.find(current, payload, prompt)[0] == answer
    except Exception:
        return False

def trace_hook(kind, message=''):
    # No prompt text, credentials or cached response content in logs.
    try:
        auto_cache.HOME.mkdir(parents=True, exist_ok=True)
        with (auto_cache.HOME / 'cache_debug.log').open('a', encoding='utf-8') as log:
            log.write(f'{datetime.now()} | HOOK exact-reuse-r2 | {kind} | {message} | {Path(__file__).resolve()}\n')
    except OSError:
        pass


def local_exact_lookup(config, payload, prompt):
    # Validate the active identity before revealing a locally stored answer.
    try:
        current = load()
        if not shared_cache.same_pairing(config, current):
            return None
        me = request('/api/me', config=current, timeout=5)
        if me.get('id') != current['user']['id'] or me.get('org_id') != current['user'].get('org_id'):
            return None
        answer, score = auto_cache.find(current, payload, prompt)
        return answer if score is None and isinstance(answer, str) and answer.strip() else None
    except Exception:
        return None


def review_finding(item):
    """Map BERT output to the existing review contract, retaining the decision ID."""
    if item.get('kind') != 'model_guidance':
        return item
    comparison = item.get('comparison') or {}
    current = (comparison.get('before') or {}).get('model')
    candidate = (comparison.get('after') or {}).get('model')
    # The model_switch dialog explicitly claims a cheaper alternative.
    if (current and candidate and current != candidate
            and not comparison.get('configured_default')
            and (comparison.get('potential_cost_percent') or 0) > 0):
        return dict(item, kind='model_switch')
    # Keep unpriced guidance on the server, outside the model-switch dialog.
    return None


def model_context(meta, platform, payload):
    current = payload.get('model')
    if isinstance(current, str) and 0 < len(current) <= 180:
        meta['model'] = current
    if not meta.get('model_guidance') or platform != 'codex':
        return
    import os
    from pathlib import Path
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    if not meta.get('model'):
        try:
            import tomllib
            default = tomllib.loads((home / 'config.toml').read_text(encoding='utf-8-sig')).get('model')
            if isinstance(default, str) and 0 < len(default) <= 180:
                meta['guidance_default'] = default
        except (ImportError, OSError, ValueError):
            pass
    try:
        catalogue = json.loads((home / 'models_cache.json').read_text(encoding='utf-8-sig'))
        meta['available_model_ids'] = [
            row['slug'] for row in catalogue['models']
            if isinstance(row, dict) and row.get('visibility') == 'list'
            and isinstance(row.get('slug'), str) and len(row['slug']) <= 180
        ][:100]
    except (OSError, ValueError, KeyError, TypeError):
        pass


def report_decision(cfg, data, path='/api/decision'):
    # Retrying the identical ID is safe for both decision endpoints.
    for _ in range(2):
        try:
            return request(path, data, cfg, timeout=2)
        except Exception:
            continue
    trace_hook('decision', 'Dashboard update failed after retry')
    print('AI Receipt: dashboard update failed after retry.', file=sys.stderr)


def report_local(cfg, payload, platform, kind, status, proposal='', answer=None):
    if not cfg.get('token'):
        return
    model = payload.get('model')
    session = payload.get('sessionId') or payload.get('session_id') or payload.get('conversation_id')
    from hashlib import sha256
    session_hash = sha256(str(session).encode()).hexdigest() if session else None
    return report_decision(cfg, dict(
        request_id=uuid4().hex, platform=platform, kind=kind, decision=status,
        model=model if isinstance(model, str) and len(model) <= 180 else None,
        tokens=token_estimate(payload['prompt']), proposed=token_estimate(proposal),
        **({'session': session_hash} if session_hash else {}),
        **({'expected_output': token_estimate(answer)} if isinstance(answer, str) and answer else {})
    ), '/api/hooks/local-decision')


def finish_native_review(platform, cfg, prompt, proposal, items, choice):
    selected_item = next((item for item in items if item['kind'] == choice.get('kind')), {})
    edited = selected_item.get('local_proposal', proposal)
    blocked = (platform != 'copilot' and choice.get('status') == 'accepted_block_requested'
               and choice.get('kind') in ('redaction', 'repository_context')
               and edited != prompt)
    selected=[i['id'] for i in items if i.get('id') and i['kind']==choice.get('kind') and choice.get('status','').startswith('accepted')]
    rejected=[i['id'] for i in items if i.get('id') and i['id'] not in selected]
    for ids,decision in ((selected,'accepted_block_requested' if blocked else 'accepted_manual'),(rejected,'rejected')):
        if ids:
            report_decision(cfg, {'ids': ids, 'decision': decision})
    if blocked:
        reason='AI Receipt: reviewed prompt copied. Paste it to submit the optimised request.'
        if platform == 'cursor':
            return {'continue': False, 'user_message': reason}
        return {'decision': 'deny' if platform == 'gemini' else 'block', 'reason': reason}
    return {}


def block_submission(reason, native, platform=None):
    if native and platform == 'cursor':
        return {'continue': False, 'user_message': reason}
    if native and platform == 'gemini':
        return {'decision': 'deny', 'reason': reason}
    if native and platform == 'copilot':
        return {}
    result = {'decision': 'block', 'reason': reason}
    if not native:
        result.update({'continue': False, 'stopReason': reason})
    return result


def run(platform, payload, config=None):
    """Compatibility entry for previously registered user-level commands."""
    from portable_platforms import REVIEW_EVENTS
    if platform not in REVIEW_EVENTS:
        return {}
    return main(platform, payload, config)


def workspace_reviews_submission(payload):
    """Copilot loads both user and project hooks. Let the project review once."""
    import re
    cwd = payload.get('cwd')
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return False
    root = Path(cwd)
    for folder in (root, *root.parents):
        registration = folder / '.github/hooks/ai-receipt.json'
        if registration.is_file():
            try:
                hooks = json.loads(registration.read_text(encoding='utf-8-sig'))['hooks']
                for entry in hooks.get('userPromptSubmitted', []):
                    command = entry.get('powershell' if os.name == 'nt' else 'bash', '')
                    if isinstance(command, str) and re.search(r"""[/\\]hook[.]py['"]?\s+(?:reuse_prompt|prompt)(?:\s|$)""", command):
                        return True
            except (ValueError, KeyError, AttributeError, TypeError, OSError):
                return False
        if (folder / '.git').exists():
            break
    return False


def main(kind,payload,config=None):
    from portable_platforms import REVIEW_EVENTS
    config = config or load()
    if kind == 'codex' and os.getenv('AI_RECEIPT_CODEX_TRANSPORT') == '1':
        config = dict(config, compression_consent=False)
    native = kind in REVIEW_EVENTS
    platform = kind if native else 'copilot'
    if native and platform == 'copilot' and workspace_reviews_submission(payload):
        trace_hook(platform, 'workspace hook owns prompt review')
        return {}
    if native:
        if config.get('portable_active') is False or platform not in config.get('portable_advice', []):
            return {}
        kind = 'prompt'
    trace_hook(platform if native else kind, 'entry')
    session = str(payload.get('sessionId') or payload.get('session_id') or payload.get('conversation_id') or 'unknown')
    legacy = not native and config.get('legacy', False)
    if not native and kind in ('reuse_prompt','prompt'):
        native_execution.flush(config, request)
        native_execution.clear(config, payload)
    if kind in ('prompt','transform','reuse_prompt'):
        prompt=payload.get('prompt','');
        if not isinstance(prompt,str) or not prompt.strip(): return {}
        if kind == 'transform' and auto_cache.reuse_rejected(config, payload, prompt):
            digest = auto_cache.take_approved_digest(config, payload, prompt)
            if digest:
                candidate, engines = caveman_proposal(prompt, config)
                if engines and fingerprint([payload.get('cwd'), candidate]) == digest:
                    rewrite = rewrite_transformed(prompt, payload.get('transformedPrompt'), candidate)
                    if rewrite:
                        native_execution.bind_rewrite(config, payload, candidate, rewrite)
                        return {'modifiedTransformedPrompt': rewrite}
                trace_hook(kind, 'Approved compression unavailable; continuing unchanged')
            return {}
        remembered = False
        copy_only = native and platform == 'copilot'
        codex_capture = platform == 'codex' and config.get('cache_enabled') and config.get('auto_cache')
        if codex_capture:
            prompt = prompt.rstrip('\r\n')
            payload = dict(payload, prompt=prompt)
            # Codex exposes its rollout file on prompt submission, but its
            # installed hook may not include a Stop callback. Capture the
            # completed previous turn before registering this submission.
            try:
                auto_cache.previous_codex_turn(config, payload)
            except Exception as exc:
                trace_hook(kind, 'previous Codex turn capture failed: ' + type(exc).__name__)
        if not native or codex_capture:
            remembered = auto_cache.remember_submission(config, payload, prompt)
        # Exact reuse is resolved before compression/routing/metadata analysis.
        # CLI Copilot supports copying a suggestion while the request continues.
        reuse = not native or config.get('cache_enabled')
        if reuse and kind in ('prompt','reuse_prompt'):
            answer = shared_cache.private_lookup(prompt, config, payload)
            source = 'private-server' if answer is not None else None
            if answer is None:
                answer = shared_cache.native_lookup(prompt, config, payload)
                if answer is not None:
                    source = 'approved-team'
            if answer is None:
                answer = local_exact_lookup(config, payload, prompt)
                if answer is not None:
                    source = 'private-local'
            if answer is not None:
                trace_hook(kind, 'exact answer found: ' + source)
                def revalidate():
                    if source == 'private-server':
                        current = shared_cache.private_lookup(prompt, config, payload, accept=True)
                    elif source == 'approved-team':
                        current = shared_cache.native_confirm(prompt, config, payload)
                    else:
                        current = local_exact_lookup(config, payload, prompt)
                    return current == answer
                options = [{'kind':'exact_response_cache', 'reason':'Review the saved answer before reusing it.'}]
                candidate, engines = caveman_proposal(prompt, config)
                direct = kind == 'reuse_prompt' and bool(remembered)
                if engines and candidate and candidate != prompt:
                    options.append({'kind':'prompt_compression', 'can_transform':direct,
                                    'reason':'Use the shorter prompt for a fresh answer.' if direct else
                                             'A shorter prompt is available.'})
                choice = popup(options, prompt, candidate, answer, legacy=not copy_only,
                               transform=direct, timeout_ms=None, validate_reuse=revalidate)
                if len(options) == 1 and 'kind' not in choice:
                    choice['kind'] = options[0]['kind']
                if choice.get('kind') == 'prompt_compression' and len(options) > 1:
                    if direct and choice.get('status') == 'accepted_transform_requested':
                        recorded = report_local(config, payload, platform, 'prompt_compression', choice['status'], candidate)
                        if not native and isinstance(recorded, dict):
                            native_execution.arm(config, payload, recorded.get('id'), candidate, pending=True)
                        elif not native:
                            native_execution.debug('Compression approval report returned no finding ID')
                        if not native:
                            auto_cache.mark_reuse_rejected(config, payload, prompt, approved=candidate)
                        return {}
                    if choice.get('status') == 'accepted_manual':
                        report_local(config, payload, platform, 'prompt_compression', 'accepted_manual', candidate)
                        return {}
                if choice.get('kind') == 'exact_response_cache' and choice.get('status') in ('accepted_local_reuse', 'accepted_block_requested', 'accepted_manual') and revalidate():
                    if not native or codex_capture:
                        auto_cache.discard_submission(payload)
                    if copy_only:
                        report_local(config, payload, platform, 'exact_response_cache', 'accepted_manual', answer=answer)
                        return {}
                    report_local(config, payload, platform, 'exact_response_cache', 'accepted_block_requested', answer=answer)
                    trace_hook(kind, 'exact answer accepted; blocking decision returned')
                    return block_submission('AI Receipt: previous answer reused.', native, platform)
                if not native:
                    auto_cache.mark_reuse_rejected(config, payload, prompt)
                if choice.get('status') in ('rejected', 'expired'):
                    selected_kind = choice.get('kind')
                    if selected_kind == 'prompt_compression' and len(options) > 1:
                        report_local(config, payload, platform, selected_kind, choice['status'], candidate)
                    else:
                        report_local(config, payload, platform, 'exact_response_cache', choice['status'], answer=answer)
                trace_hook(kind, 'reuse rejected or no longer authorised; original prompt continues')
                return {}
            trace_hook(kind, 'no accessible exact answer')
            # Semantic reuse is attempted ONLY after every existing exact path misses.
            import semantic_cache
            candidate = semantic_cache.lookup(prompt, config, payload, platform)
            if candidate is not None:
                trace_hook(kind, 'semantic answer candidate found')
                def revalidate_semantic():
                    return semantic_cache.confirm(prompt, config, payload, candidate)
                reason = (f"Nearest saved answer (cosine similarity {candidate['score']:.3f}). "
                          "Review whether it answers this prompt; similarity does not prove equivalence.")
                if not candidate.get("threshold_configured"):
                    reason += " No calibrated cutoff is configured: the nearest answer may be unrelated."
                choice = popup([{'kind':'semantic_response_cache','reason':reason}],
                               prompt, None, candidate['answer'], legacy=not copy_only, timeout_ms=None,
                               validate_reuse=revalidate_semantic)
                if choice.get('status') in ('accepted_local_reuse','accepted_block_requested','accepted_manual') and revalidate_semantic():
                    if not native or codex_capture:
                        auto_cache.discard_submission(payload)
                    if copy_only:
                        if candidate.get('finding_id'):
                            report_decision(config, {'ids':[candidate['finding_id']], 'decision':'accepted_manual'})
                        return {}
                    semantic_cache.decision(config, candidate, True)
                    trace_hook(kind, 'semantic answer accepted; blocking decision returned')
                    return block_submission('AI Receipt: previous answer reused.', native, platform)
                if not native:
                    auto_cache.mark_reuse_rejected(config, payload, prompt)
                semantic_cache.decision(config, candidate, False)
                trace_hook(kind, 'semantic reuse rejected or no longer authorised; original prompt continues')
                return {}
            else:
                trace_hook(kind, 'no accessible semantic answer')
            if kind == 'reuse_prompt':
                return {}
        model=None if native else payload.get('model') or config.get('selected_model') or None
        model=model if isinstance(model,str) else None
        candidate,engines=caveman_proposal(prompt,config)
        meta,proposal=features(prompt,session,model,config.get('semantic',False) and not config.get('matching_consent'),proposal=candidate)
        matching_metadata(meta,prompt,config)
        # Native Copilot hook may omit current model, model list and conversation context.
        # Do not assert a complete request from a bare prompt. An explicit supported adapter can supply these fields.
        meta['platform']=platform
        from features import request_model_guidance
        request_model_guidance(meta,prompt,config)
        if native:
            meta.update(cache_eligible=False, cache_hit=False)
            model_context(meta, platform, payload)
        elif config.get('routing_consent') and payload.get('receiptContextComplete') is True and payload.get('model') and isinstance(payload.get('receiptAvailableModels'),list):
            meta.update(routing_context_complete=True,routing_consent=True,available_model_ids=payload['receiptAvailableModels'])
            if not meta['sensitive'] and not meta['context_heavy'] and not meta['attachment_hint'] and len(prompt)<=12000: meta['routing_text']=prompt
        answer, score = None, None
        shared = False
        if kind == 'prompt' and legacy and config.get('cache_enabled') and not meta['sensitive']:
            embedding = meta['embedding'] if meta['embedding_kind']=='minilm-v2' else None
            if answer is None:
                answer, score = auto_cache.find(config, payload, prompt, embedding)
            # Automatic cache must match the local account and workspace; never reuse arbitrary manual records.
            if answer is not None and score is None:
                answer = None  # exact local answers must use the authenticated path above
            if answer is not None:
                meta['cache_eligible'] = True
            meta['cache_hit'] = answer is not None and score is None
            meta['semantic_cache_score'] = score
        transformed=payload.get('transformedPrompt')
        can_transform=kind=='transform' and rewrite_transformed(prompt,transformed,proposal) is not None
        local_rewrites={}
        try:
            result=request('/api/analyse',meta,config,timeout=8)
        except Exception as error:
            trace_hook(platform, 'analysis unavailable: ' + type(error).__name__)
            findings = []
            if meta['sensitive'] and proposal != prompt:
                findings.append({'kind': 'redaction', 'reason': 'Review possible sensitive content before sending.'})
            elif engines and proposal != prompt:
                findings.append({'kind': 'prompt_compression', 'reason': 'A shorter prompt is available.'})
            result = {'findings': findings}
        items = [review for item in result.get('findings', [])
                 if (review := review_finding(item)) is not None]
        if answer and kind in ('prompt', 'transform'):

            cache_items = [
                item for item in items
                if item['kind'] in (
                    'exact_response_cache',
                    'semantic_response_cache'
                )
            ]

            if score is None and not cache_items:
                cache_items = [
                    {
                        'kind': 'exact_response_cache',
                        'reason': (
                            'A previously saved answer was found '
                            'for this exact prompt. Review it before reuse.'
                        )
                    }
                ]

            items = cache_items or [{'kind':'semantic_response_cache' if score is not None else 'exact_response_cache','reason':'A previous answer was found. Review before reuse.'}]
            if shared:
                items = [dict(next((i for i in cache_items if i['kind']=='exact_response_cache'), {}), kind='exact_response_cache', reason='Approved team answer found. Check that it fits your current conversation before reusing.')]


        else:
            items = [
                item for item in items
                if item['kind'] not in (
                    'exact_response_cache',
                    'semantic_response_cache'
                )
            ]       
        if not answer and kind in ('prompt','transform') and not meta['sensitive']:
            try: repo=repository_proposal(config,payload,prompt)
            except Exception: repo=None
            if repo:
                rewrite=rewrite_transformed(prompt,transformed,repo) if kind=='transform' else None
                local_rewrites['repository_context']=rewrite
                items.append({'kind':'repository_context','reason':'Relevant file and symbol hints were retrieved from your local Git workspace. They may reduce exploration; actual token savings are unknown.','local_proposal':repo,'can_transform':rewrite is not None})
        for item in items:
            if item['kind'] in ('prompt_compression','redaction'):
                if item['kind']=='prompt_compression':
                    item['reason'] += ' Engine: ' + (' + '.join(engines) if engines else 'Caveman') + '. Savings are estimates.'
                item['can_transform']=can_transform
                local_rewrites[item['kind']]=rewrite_transformed(prompt,transformed,proposal) if can_transform else None
        # Advisory findings remain on the dashboard. Interrupt only for actionable, substantial opportunities.
        def worth_interrupting(item):
            kind=item.get('kind')
            if kind in ('redaction','exact_response_cache','semantic_response_cache','model_switch'): return True
            if kind in ('exact_repetition','semantic_similarity'): return False  # metadata-only findings remain on dashboard
            if kind=='prompt_compression':
                comp=item.get('comparison') or {}; before=(comp.get('before') or {}).get('input') or meta.get('tokens',0)
                saved=comp.get('potential_input_tokens_saved',meta.get('tokens',0)-meta.get('compressed_tokens',0)) or 0
                return bool(engines) and proposal!=prompt and before>0 and saved>0
            if kind=='repository_context': return bool(item.get('local_proposal'))
            return False
        items=[i for i in items if worth_interrupting(i)]
        if not items:
            print('AI Receipt: no optimisation findings', file=sys.stderr)
            return {}
        choice = popup(
                items,
                prompt,
                proposal,
                answer,
                legacy=(platform != 'copilot' if native else legacy and kind == 'prompt'),
                **({'switch_model': lambda model: switch_codex_model(payload['session_id'], payload['turn_id'], model)}
                   if platform == 'codex' and payload.get('session_id') and payload.get('turn_id') else {}),
                currency=result.get('currency_inr'),
                transform=(
                    kind == 'transform'
                    and any(x.get('can_transform') for x in items)
                ),
                timeout_ms=None,
                **({'validate_reuse': lambda: shared_cache.native_confirm(prompt, config, payload) == answer} if shared else {'validate_reuse': lambda: confirm_private(config,payload,prompt,answer)} if answer else {})
            )
        if choice.get('kind') == 'repository_context' and (choice.get('status','').startswith('accepted_') or choice.get('status') in ('rejected','expired')):
            report_local(config, payload, platform, 'repository_context', choice['status'], repo)
        if native:
            return finish_native_review(platform, config, prompt, proposal, items, choice)
    else:
        if kind == 'stop':
            if native_execution.confirm(config, payload, request):
                trace_hook(kind, 'Applied compression evidence recorded')
            try:
                if auto_cache.capture(config, payload):
                    print('AI Receipt: approved or private eligible answer saved', file=sys.stderr)
                elif config.get('auto_cache'):
                    print('AI Receipt: no eligible completed standalone transcript to cache', file=sys.stderr)
            except Exception:
                print('AI Receipt: local capture failed; continuing', file=sys.stderr)
        name=payload.get('toolName') or payload.get('tool_name') or 'unknown';args=payload.get('toolArgs',payload.get('tool_input'));result_value=payload.get('toolResult',payload.get('tool_response',payload.get('error')))
        meta={'kind':kind,'session':hashlib.sha256(str(session).encode()).hexdigest(),'tool':str(name)[:180] if kind.startswith('tool_') else None,'hash':fingerprint([name,args]) if kind.startswith('tool_') else None,'result_hash':fingerprint(result_value) if result_value is not None else None}
        result=request('/api/tool',meta,config,timeout=4);items=result.get('findings',[])
        if not items: return {}
        choice=popup(items,tool=kind=='tool_pre',timeout_ms=None)
    ids = [item['id'] for item in items if item.get('id')]
    if choice['status'] in ('rejected', 'expired'):
        if ids:
            report_decision(config, {'ids': ids, 'decision': choice['status']})
    else:
        selected = [item['id'] for item in items if item.get('id') and item['kind'] == choice['kind']]
        if selected:
            report_decision(config, {'ids': selected, 'decision': choice['status']})
        rest = [key for key in ids if key not in selected]
        if rest:
            report_decision(config, {'ids': rest, 'decision': 'rejected'})
    if kind == 'transform' and choice.get('kind') == 'prompt_compression':
        native_execution.debug('Compression transformation selected' if choice.get('status') == 'accepted_transform_requested' else 'Compression not selected for automatic transformation')
    if kind=='transform' and choice['status']=='accepted_transform_requested' and local_rewrites.get(choice['kind']):
        rewrite = local_rewrites[choice['kind']]
        if choice['kind']=='prompt_compression' and len(selected)==1:
            native_execution.arm(config, payload, selected[0], rewrite)
        elif choice['kind'] == 'prompt_compression':
            native_execution.debug('Compression rewrite has no unique finding ID')
        return {'modifiedTransformedPrompt':rewrite}
    if kind == 'prompt' and legacy and choice['kind'] in ('exact_response_cache', 'semantic_response_cache') and answer and choice['status'] in ('accepted_local_reuse', 'accepted_block_requested'):
        auto_cache.discard_submission(payload)
        return {'continue':False, 'stopReason':'AI Receipt: cached answer copied; cancellation requested.', 'decision':'block', 'reason':'AI Receipt: cached answer copied; cancellation requested.'}
    if choice['status']=='accepted_block_requested':
        if kind=='prompt' and legacy and choice['kind'] in ('redaction','repository_context'): return {'decision':'block','reason':'AI Receipt: user requested optimisation. Review and resubmit manually.', 'continue':False,'stopReason':'AI Receipt: user requested optimisation. Review and resubmit manually.'}
        if kind=='tool_pre' and choice['kind']=='redundant_tool':
            if legacy: return {'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'deny','permissionDecisionReason':'User declined repeated operation'}}
            return {'permissionDecision':'deny','permissionDecisionReason':'User declined repeated operation'}
    return {}
if __name__=='__main__':
    try:
        cfg=None
        if len(sys.argv)>2 and sys.argv[2] in ('legacy','modern'):
            cfg=load();cfg['legacy']=sys.argv[2]=='legacy'
        output=main(sys.argv[1],json.load(sys.stdin),cfg)
    except Exception as exc: output={}; print('AI Receipt hook failed: '+type(exc).__name__+'; continuing.',file=sys.stderr)
    print(json.dumps(output))
