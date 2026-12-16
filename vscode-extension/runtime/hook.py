# ==============================================================================
# File: integration/hook.py
# What this file does in our project:
#   This is the native AI client hook entrypoint for AI Receipt (primarily
#   targeted at Copilot / hook-enabled AI coding assistants). Whenever the host
#   AI tool fires a lifecycle event (prompt submission, prompt transformation,
#   tool pre/post execution, or stop), it invokes this script via stdin/stdout.
#
# What it is responsible for:
#   1. Checking exact and semantic response caches before any prompt reaches
#      the remote model, and blocking/cancelling redundant calls if the user
#      accepts a saved answer.
#   2. Extracting privacy-safe metadata and local optimisation proposals
#      (prompt compression, redaction, workspace repository hints) and sending
#      metadata to the AI Receipt backend (`/api/analyse`, `/api/tool`).
#   3. Displaying a local Tkinter review popup so the user explicitly consents
#      before copying, rewriting, switching models, or stopping a request.
#   4. Reporting user accept/reject/expired decisions back to `/api/decision`
#      and failing open (`{}`) on any integration error so the user's workflow
#      is never broken.
# ==============================================================================
"""Native Copilot hook; local review popup and metadata only. Always fail open on integration errors."""
# Import standard-library JSON parsing/serialization, CLI argv/stderr access, and OS utilities.
import json,sys,os
# Import Path for safe cross-platform filesystem path handling in debug tracing.
from pathlib import Path
# Import datetime to timestamp diagnostic entries written to the hook trace log.
from datetime import datetime
# Import config loader and authenticated HTTP request helper for talking to the AI Receipt server.
from client import load,request
# Import local prompt feature extraction, PII redaction, and matching metadata helpers.
from features import features,redact,matching_metadata
# Import the Caveman local prompt-compression engine wrapper to propose shorter prompts.
from compression_client import caveman_proposal
# Import deterministic hashing/fingerprinting so tool names, args, and sessions stay anonymous.
from analysis_rules import fingerprint
# Import local automatic cache storage and rejection-tracking helpers.
import auto_cache
# Import shared/team and private server-backed cache lookup and confirmation helpers.
import shared_cache
# Import local Git repository context helper to suggest relevant file/symbol hints.
from workspace_context import propose as repository_proposal

# Safely substitute a proposed prompt into a host-transformed prompt string without corrupting surrounding wrappers.
def rewrite_transformed(original, transformed, proposal):
    # Bail out if transformed text is missing/non-string, proposal is empty or unchanged, or original is empty.
    if not isinstance(transformed,str) or not proposal or proposal==original or not original:return None
    # Fast path: if the host did not wrap or alter the original prompt at all, return the proposal directly.
    if transformed==original:return proposal
    # Only replace a unique verbatim prompt, with unambiguous line boundaries.
    # Reject replacement if the original prompt does not appear exactly once inside the transformed string.
    if transformed.count(original)!=1:return None
    # Locate the unique start and end character offsets of the original prompt inside transformed.
    start=transformed.index(original);end=start+len(original)
    # Require that the match starts and ends on line boundaries (\n or \r) or string edges so we never slice mid-word or mid-JSON.
    if (start and transformed[start-1] not in "\n\r") or (end<len(transformed) and transformed[end] not in "\n\r"):return None
    # Splice the proposal in place of the original prompt while preserving all surrounding host-added context.
    return transformed[:start]+proposal+transformed[end:]

# Display a local modal-like Tkinter review window so the user can inspect one optimisation finding at a time and explicitly accept or reject it.
def popup(items, original=None, proposal=None, answer=None, legacy=False,
          tool=False, currency=None, transform=False, timeout_ms=None, execute_model=False, validate_reuse=None, execute_reuse=False):
    """Show one selected finding at a time; keep the existing decision contract."""
    # Lazy-import tkinter so headless/no-op hook paths avoid GUI startup overhead until needed.
    import tkinter as tk
    # Import ttk for styled Combobox (finding switcher) and Scrollbar/Progressbar widgets.
    from tkinter import ttk

    # If there are no findings to show, immediately return a rejected decision without opening a window.
    if not items:
        return {'status': 'rejected', 'kind': None}

    # Define the consistent light-mode surface palette used across the AI Receipt popup card.
    BG, CARD, BORDER = '#f3f6f8', '#ffffff', '#dce5ea'
    # Define the primary teal accent and soft tinted highlight background for savings/recommended panels.
    TEAL, SOFT = '#12665e', '#e6f2ec'
    # Define high-contrast primary text ink and secondary muted slate text colors.
    INK, MUTED = '#172a3c', '#526779'
    # Define warm amber background and text colors for test-mode and manual-action notices.
    WARN_BG, WARN_FG = '#fff5e6', '#894b00'
    # Create the root Tkinter window for the popup.
    root = tk.Tk()
    # Set the window title bar text so users immediately recognize the AI Receipt prompt.
    root.title('AI Receipt')
    # Apply the outer light gray-blue background color to the root window.
    root.configure(bg=BG)
    # Keep the popup floating above the IDE/terminal so the user doesn't miss the review prompt.
    root.attributes('-topmost', True)
    # Lock window dimensions so the layout stays crisp and doesn't get distorted by accidental dragging.
    root.resizable(False, False)
    # Default the return decision to rejected in case the window closes unexpectedly without an explicit accept.
    choice = {'status': 'rejected', 'kind': None}
    # Track the currently selected finding index in the dropdown (defaults to the first finding).
    selected = tk.IntVar(master=root, value=0)
    # Guard flag preventing close() from running twice (e.g., button click followed by WM_DELETE_WINDOW or timer).
    closed = False
    # Tuple of finding kinds that represent reusable cached responses rather than prompt rewrites.
    cache_kinds = ('exact_response_cache', 'semantic_response_cache')
    # Tuple of finding kinds that propose an updated prompt text (compression, redaction, or repo hints).
    rewrite_kinds = ('prompt_compression', 'redaction', 'repository_context')

    # Format a monetary cost value in USD or converted INR for clear display in comparison cards.
    def fmt_cost(value, code=None):
        # Return 'Unknown' when pricing data is missing so we never fabricate a $0.00 cost.
        if value is None:
            return 'Unknown'
        # Use raw value when an explicit currency code is already applied; otherwise convert USD using the INR rate if present.
        amount = value if code else value * currency if currency else value
        # Choose rupee symbol for INR values/rates, otherwise default to US dollar sign.
        symbol = '₹' if (code == 'INR' if code else bool(currency)) else '$'
        # Format tiny sub-nanodollar amounts in compact scientific/significant-digit notation so they don't round to zero.
        if amount and abs(amount) < 0.00000001:
            return f'{symbol}{amount:.3g}'
        # Format standard amounts up to 8 decimal places while stripping trailing zeros and decimal points.
        return symbol + f'{amount:.8f}'.rstrip('0').rstrip('.')

    # Format integer token counts with thousands separators, or 'Unknown' when unavailable.
    def fmt_tokens(value):
        # Use locale-independent comma grouping for readability in the popup metrics.
        return 'Unknown' if value is None else f'{value:,}'

    # Helper factory for consistently styled left-aligned Segoe UI labels inside the popup.
    def label(parent, text, size=10, bold=False, bg=CARD, fg=INK, **kwargs):
        # Build and return a configured tk.Label so every text block shares consistent typography.
        return tk.Label(parent, text=text, bg=bg, fg=fg,
                        font=('Segoe UI', size, 'bold' if bold else 'normal'),
                        justify='left', anchor='w', **kwargs)

    # Finalize the user's decision, copy any fallback text to clipboard if needed, and close the popup window.
    def close(status):
        # Allow updating the enclosing `closed` flag across button, WM close, and timer callbacks.
        nonlocal closed
        # Ignore duplicate close invocations once a decision has already been recorded.
        if closed:
            return
        # Mark the popup as closing so subsequent events cannot overwrite the user's choice.
        closed = True
        # Retrieve the finding dictionary currently selected in the UI.
        item = items[selected.get()]
        # Extract the finding kind identifier to drive status mapping and reporting.
        k = item['kind']
        # Prefer finding-specific local_proposal (e.g., repository_context) over the shared proposal parameter.
        selected_proposal=item.get('local_proposal',proposal)
        # Start with the raw button/event status ('accepted_manual', 'rejected', or 'expired').
        final_status = status
        # Initialize clipboard payload to None; only populated for manual copy flows.
        copied = None
        # When the user accepted, determine what action/status to return and whether to copy text to clipboard.
        if status == 'accepted_manual':
            # For model switches, copy the recommended model name unless the SDK executes the switch directly.
            if k == 'model_switch':
                copied = None if execute_model else (item.get('comparison') or {}).get('after', {}).get('model')
            # For prompt rewrites, copy the rewritten prompt unless the host supports inline prompt transformation.
            elif k in rewrite_kinds and selected_proposal:
                copied = None if transform and item.get("can_transform",True) else selected_proposal
            # For cached answers, re-verify authorization/freshness before accepting or copying the answer.
            elif k in cache_kinds and answer:
                # Abort acceptance and treat as rejected if the server/local cache validation fails at accept time.
                if validate_reuse is not None and not validate_reuse():
                    choice.update(status='rejected', kind=k)
                    root.destroy()
                    return
                # Copy the cached answer to clipboard unless the caller handles reuse natively.
                copied = None if execute_reuse else answer
                # Legacy submit hooks use 'accepted_local_reuse' to trigger blocking reuse handling.
                final_status = 'accepted_local_reuse' if legacy else 'accepted_manual'

            # Map accepted redundant-tool warnings to a block request when running in pre-tool hook mode.
            if tool and k == 'redundant_tool':
                final_status = 'accepted_block_requested'
            # Legacy prompt hooks block submission so the user can paste the copied rewrite manually.
            elif legacy and k in rewrite_kinds and selected_proposal:
                final_status = 'accepted_block_requested'
            # Legacy prompt hooks block submission when reusing a cached answer.
            elif legacy and k in cache_kinds and answer:
                final_status = 'accepted_block_requested'
            # Modern transform hooks return an inline rewrite payload when the finding supports transformation.
            elif transform and k in rewrite_kinds and item.get("can_transform",True):
                final_status = 'accepted_transform_requested'

            # If there is text to copy to the user's clipboard, perform the clipboard write before closing.
            if copied:
                # Guard clipboard access because X11/Windows clipboard locks can occasionally raise TclError.
                try:
                    # Clear existing clipboard contents so only our text remains.
                    root.clipboard_clear()
                    # Put the recommended model, rewritten prompt, or cached answer onto the system clipboard.
                    root.clipboard_append(str(copied))
                    # Flush Tkinter idle tasks so the clipboard data persists after the window closes on Windows/X11.
                    root.update_idletasks()
                # If clipboard access fails, keep the popup open and show an actionable retry message.
                except tk.TclError:
                    closed = False
                    error.configure(text='Could not copy to clipboard. Try again or dismiss.')
                    return
        # Record the final status and finding kind in the shared return dictionary.
        choice.update(status=final_status, kind=k)
        # Destroy the Tkinter window to exit mainloop().
        root.destroy()

    # Create the padded outer container frame inside the root window.
    outer = tk.Frame(root, bg=BG, padx=18, pady=16)
    # Pack the outer container so it fills the entire popup window.
    outer.pack(fill='both', expand=True)
    # Create the top header bar holding the AR monogram badge and title stack.
    header = tk.Frame(outer, bg=BG)
    # Place the header at the top with bottom spacing before the finding card.
    header.pack(fill='x', pady=(0, 12))
    # Render the teal "AR" badge square on the left side of the header.
    label(header, 'AR', 13, True, TEAL, CARD, padx=10, pady=8).pack(side='left')
    # Create a vertical frame next to the badge for the title and subtitle.
    title_col = tk.Frame(header, bg=BG)
    # Pack the title column to the right of the AR badge with horizontal spacing.
    title_col.pack(side='left', padx=10)
    # Display the main product title in bold.
    label(title_col, 'AI Receipt', 15, True, BG).pack(anchor='w')
    # Display the subtitle explaining the purpose of the popup.
    label(title_col, 'Optimisation opportunity', 9, False, BG, MUTED).pack(anchor='w')

    # Map internal backend finding kind keys to human-friendly headings for the dropdown and card header.
    names = {'model_switch': 'Model recommendation',
             'prompt_compression': 'Prompt compression',
             'redaction': 'Sensitive data review',
             'repository_context':'Repository navigation hints',
             'exact_repetition': 'Exact prompt match',
             'semantic_similarity': 'Similar prompt candidate',
             'exact_response_cache': 'Previous answer found',
             'semantic_response_cache': 'Review similar answer',
             'redundant_tool': 'Repeated tool operation'}
    # Look up the display title for a finding, falling back to a title-cased version of its key.
    def name(item):
        return names.get(item['kind'], item['kind'].replace('_', ' ').capitalize())

    # Show a dropdown selector only when multiple findings are available so the user can switch between them.
    if len(items) > 1:
        # Label above the finding dropdown selector.
        label(outer, 'Choose an optimisation', 9, True, BG, MUTED).pack(fill='x')
        # Read-only combobox listing numbered finding titles in priority order.
        selector = ttk.Combobox(outer, state='readonly',
                                values=[f'{i+1}. {name(item)}' for i, item in enumerate(items)])
        # Select the first finding by default.
        selector.current(0)
        # Pack the dropdown above the main card.
        selector.pack(fill='x', pady=(3, 10))
    # Create the white bordered content card where the currently selected finding's details are rendered.
    body = tk.Frame(outer, bg=CARD, padx=14, pady=12,
                    highlightbackground=BORDER, highlightthickness=1)
    # Pack the card body so it stretches horizontally and expands if needed.
    body.pack(fill='both', expand=True)
    # Reserve a warning/error label below the card (initially empty; used if clipboard copy fails).
    error = label(outer, '', 9, False, BG, WARN_FG, wraplength=440)
    # Stretch the error banner across the popup width.
    error.pack(fill='x')
    # Create a two-column action button row below the error banner.
    buttons = tk.Frame(outer, bg=BG)
    # Add vertical padding around the action buttons.
    buttons.pack(fill='x', pady=(8, 6))
    # Make both accept and reject buttons equal width using uniform grid column group 'actions'.
    buttons.columnconfigure(0, weight=1, uniform='actions')
    # Configure the second button column to match the first column's width.
    buttons.columnconfigure(1, weight=1, uniform='actions')
    # Primary accept button (label text is updated dynamically per finding in render()).
    acc = tk.Button(buttons, command=lambda: close('accepted_manual'),
                    bg=TEAL, fg=CARD, activebackground='#0e524b', activeforeground=CARD,
                    font=('Segoe UI', 10, 'bold'), relief='flat', pady=9, cursor='hand2')
    # Place the accept button in the left column with a small gap on its right.
    acc.grid(row=0, column=0, sticky='ew', padx=(0, 5))
    # Secondary reject/dismiss button (label text is also updated dynamically in render()).
    rej = tk.Button(buttons, command=lambda: close('rejected'),
                    bg=CARD, fg=INK, activebackground=BG, font=('Segoe UI', 10),
                    relief='flat', pady=9, cursor='hand2', highlightthickness=1,
                    highlightbackground=BORDER)
    # Place the reject button in the right column with a small gap on its left.
    rej.grid(row=0, column=1, sticky='ew', padx=(5, 0))
    # Footer disclaimer making clear that pre-call cost/token figures are estimates until verified.
    label(outer, 'Estimates only. No savings recorded until independently verified.',
          9, False, BG, MUTED, wraplength=440).pack(fill='x')

    # Populate or refresh the white card body for whichever finding is currently selected.
    def render():
        # Clear any widgets rendered for the previously selected finding before rebuilding the card.
        for child in body.winfo_children():
            child.destroy()
        # Reset any previous clipboard warning message when switching findings.
        error.configure(text='')
        # Fetch the currently selected finding dictionary.
        item = items[selected.get()]
        # Extract the finding type key to select the appropriate visual layout and button labels.
        k = item['kind']
        # Normalize the explanation text to a string so substring checks never fail on None.
        reason = str(item.get('reason') or '')
        # Detect simulated test-mode findings so we can display a prominent amber disclaimer banner.
        test = 'TEST ONLY' in reason.upper()
        # Safely unpack optional before/after comparison metrics attached by the backend.
        comparison = item.get('comparison') or {}
        # Extract the baseline ("before" optimisation) metrics dictionary.
        before = comparison.get('before') or {}
        # Extract the proposed ("after" optimisation) metrics dictionary.
        after = comparison.get('after') or {}
        # Flag whether this finding recommends switching to a cheaper model.
        is_model = k == 'model_switch'
        # Flag whether this finding recommends compressing the prompt.
        is_compression = k == 'prompt_compression'
        # Use the finding-specific proposal if supplied (e.g., repo hints), else fall back to the main proposal.
        selected_proposal = item.get('local_proposal', proposal)
        # Render a test-mode banner whenever simulated pricing/availability is active.
        if test:
            label(body, 'TEST MODE  •  Simulated prices and availability', 9, True,
                  WARN_BG, WARN_FG, padx=7, pady=5, wraplength=410).pack(fill='x', pady=(0, 8))
        # Show the primary finding heading inside the card.
        label(body, 'Cheaper model available' if is_model else name(item), 13, True).pack(fill='x')
        # Display the backend explanation reason, except in model test mode where a fixed test message is shown.
        if not is_model or not test:
            label(body, reason, 9, False, CARD, MUTED, wraplength=420).pack(fill='x', pady=(5, 8))
        else:
            # Explain why a model recommendation appeared during test routing without leaking raw test markers.
            label(body, 'A lower-cost model qualifies under the test routing policy.',
                  9, False, CARD, MUTED, wraplength=420).pack(fill='x', pady=(5, 8))

        # Render side-by-side before/after comparison panels and savings summary for non-cache findings with comparison data.
        if comparison and k not in cache_kinds:
            # Container frame holding the two equal-width before/after comparison cards.
            pair = tk.Frame(body, bg=CARD)
            # Pack the comparison row with slight vertical margins.
            pair.pack(fill='x', pady=(3, 8))
            # Give the left ("before") panel half of the available width.
            pair.columnconfigure(0, weight=1, uniform='pair')
            # Give the right ("after") panel the matching half width.
            pair.columnconfigure(1, weight=1, uniform='pair')
            # Render the left (baseline) and right (proposed) comparison panels using one shared loop.
            for idx, (data, heading, bg, edge) in enumerate((
                    (before, 'CURRENT MODEL' if is_model else 'ORIGINAL PROMPT' if is_compression else 'BEFORE', BG, BORDER),
                    (after, 'RECOMMENDED MODEL' if is_model else 'OPTIMISED PROMPT' if is_compression else 'AFTER', SOFT, TEAL))):
                # Create the bordered sub-panel for either the baseline or recommended option.
                panel = tk.Frame(pair, bg=bg, padx=10, pady=9,
                                 highlightbackground=edge, highlightthickness=1)
                # Position left panel in column 0 and right panel in column 1 with a center gap.
                panel.grid(row=0, column=idx, sticky='nsew', padx=(0, 4) if idx == 0 else (4, 0))
                # Render the uppercase panel header label (muted for before, teal for after).
                label(panel, heading, 8, True, bg, TEAL if idx else MUTED).pack(fill='x')
                # For model-switch findings, display the model name prominently inside each panel.
                if is_model:
                    label(panel, str(data.get('model') or 'Unknown'), 11, True,
                          bg, INK, wraplength=176).pack(fill='x', pady=(4, 3))
                # For prompt compression, show scrollable original vs. compressed prompt previews and token counts.
                if is_compression:
                    # Preview shown locally; consented compression runs on the backend.
                    # Pick the original prompt for panel 0 and the proposed compressed text for panel 1.
                    prompt_text = (selected_proposal if idx else original) or ''
                    # Frame pairing the scrollable Text widget with its vertical scrollbar.
                    preview_row = tk.Frame(panel, bg=bg)
                    # Pack the prompt preview container inside the panel.
                    preview_row.pack(fill='x', pady=(5, 4))
                    # Read-only-to-be text box showing up to 5 wrapped lines of prompt text.
                    preview_box = tk.Text(preview_row, height=5, width=18, wrap='word',
                                          bg=bg, fg=INK, font=('Segoe UI', 9), relief='flat',
                                          padx=3, pady=3)
                    # Vertical scrollbar linked to the prompt preview text box.
                    scrollbar = ttk.Scrollbar(preview_row, orient='vertical', command=preview_box.yview)
                    # Wire text-box scrolling back to the scrollbar thumb position.
                    preview_box.configure(yscrollcommand=scrollbar.set)
                    # Attach the scrollbar to the right edge of the preview row.
                    scrollbar.pack(side='right', fill='y')
                    # Expand the text preview across the remaining horizontal space.
                    preview_box.pack(side='left', fill='both', expand=True)
                    # Populate the preview widget with the prompt string.
                    preview_box.insert('1.0', prompt_text)
                    # Lock the widget to read-only so the user can inspect/copy without editing inside the popup.
                    preview_box.configure(state='disabled')
                    # Highlight the estimated input token count in large bold digits.
                    label(panel, f"{fmt_tokens(data.get('input'))} tokens", 15, True,
                          bg, TEAL if idx else INK).pack(fill='x', pady=(4, 0))
                    # Subtitle clarifying what the large token figure represents.
                    label(panel, 'Estimated input tokens', 8, False, bg, MUTED).pack(fill='x')
                # Display estimated input cost in the configured currency (preferring server-formatted 'amount' over raw 'usd').
                label(panel, fmt_cost(data.get('amount'), comparison.get('currency')) if 'amount' in data else fmt_cost(data.get('usd')), 12, True, bg).pack(fill='x', pady=(4, 1))
                # Subtitle under the monetary figure.
                label(panel, 'Estimated input cost', 8, False, bg, MUTED).pack(fill='x')
                # For non-compression findings (which don't show the big token header above), show token count below cost.
                if not is_compression:
                    label(panel, f"{fmt_tokens(data.get('input'))} input tokens (est.)", 9,
                          False, bg, MUTED, wraplength=176).pack(fill='x', pady=(4, 0))
            # Soft-tinted summary banner below the comparison pair highlighting estimated savings.
            savings = tk.Frame(body, bg=SOFT, padx=10, pady=9)
            # Pack the savings banner across the full card width.
            savings.pack(fill='x')
            # Extract the percentage cost reduction estimated by the backend.
            pct = comparison.get('potential_cost_percent')
            # Format the percentage or show 'Unknown' if pricing is unavailable.
            pct_text = 'Unknown' if pct is None else f'{pct:g}%'
            # For prompt compression, emphasize token reduction percentage and visual progress bar first.
            if is_compression:
                # Read integer before/after input token estimates.
                bt, at = before.get('input'), after.get('input')
                # Validate that both token counts are sane non-negative integers with after <= before.
                valid = (isinstance(bt, int) and isinstance(at, int) and bt > 0 and 0 <= at <= bt)
                # When valid token counts exist, compute and display saved tokens and a visual bar.
                if valid:
                    # Compute how many estimated input tokens the compression removes.
                    saved = bt - at
                    # Compute percentage reduction relative to original token count.
                    token_pct = 100 * saved / bt
                    # Headline displaying the token reduction percentage.
                    label(savings, f'{token_pct:.2f}'.rstrip('0').rstrip('.') + '% token reduction',
                          18, True, SOFT, TEAL).pack(fill='x')
                    # Sub-headline showing exact count of saved input tokens.
                    label(savings, f'{saved:,} estimated input tokens saved',
                          10, True, SOFT, TEAL).pack(fill='x')
                    # Visual progress bar proportional to the percentage of tokens saved.
                    bar = ttk.Progressbar(savings, maximum=100, value=token_pct, mode='determinate')
                    # Pack the progress bar inside the savings box.
                    bar.pack(fill='x', pady=(5, 4))
                else:
                    # Fallback header when token counts are missing or inconsistent.
                    label(savings, 'Token reduction unavailable', 13, True, SOFT, TEAL).pack(fill='x')
                # Always show estimated input cost percentage reduction beneath token metrics.
                label(savings, 'Estimated input cost reduction: ' + pct_text,
                      10, False, SOFT, INK).pack(fill='x')
            else:
                # For model switches / other findings, highlight cost percentage reduction as the primary metric.
                label(savings, pct_text, 21, True, SOFT, TEAL).pack(fill='x')
                # Caption describing the large percentage figure.
                label(savings, 'Estimated input cost reduction', 9, True, SOFT, TEAL).pack(fill='x')
            # Show estimated monetary savings in either converted local currency or USD.
            label(savings, 'Potential savings: ' + (fmt_cost(comparison.get('potential_cost_saved'), comparison.get('currency')) if 'potential_cost_saved' in comparison else fmt_cost(comparison.get('potential_usd_saved'))),
                  10, False, SOFT, INK, wraplength=400).pack(fill='x', pady=(4, 0))
            # Extract estimated CO2 grams saved from the comparison payload.
            carbon = comparison.get('potential_co2_g_saved')
            # Display estimated CO2 savings in grams, or 'Unknown' if not computed.
            label(savings, 'CO₂ savings: ' + ('Unknown' if carbon is None else f'{carbon:.6g} g'),
                  9, False, SOFT, MUTED).pack(fill='x')
            # For compression, show which model's tokenizer/pricing was used and warn if pricing was missing.
            if is_compression:
                # Resolve the model name associated with the baseline cost estimate.
                model_name = before.get('model') or 'Unknown'
                # Display the model name beneath the savings box.
                label(body, 'Model: ' + str(model_name), 9, False, CARD, MUTED,
                      wraplength=420).pack(fill='x', pady=(5, 0))
                # Explain why cost fields show 'Unknown' when pricing lookup could not resolve the model.
                if before.get('usd') is None or after.get('usd') is None:
                    label(body, 'Cost unavailable: model or pricing information missing.',
                          9, False, CARD, MUTED, wraplength=420).pack(fill='x')
            # Clarify that pre-send estimates cover input tokens only because model output length is unknown beforehand.
            label(body, 'Output tokens and output cost are not predicted.', 9, False,
                  CARD, MUTED, wraplength=420).pack(fill='x', pady=(6, 0))
        # Configure warning banner and button labels specifically for model-switch findings.
        if is_model:
            # Inform the user whether accepting switches the SDK call automatically or only copies the model name.
            label(body, ('Accepting selects this model for the SDK-owned request.' if execute_model else 'Manual switch required. Accepting copies the model name when available; it does not change your AI provider model.'), 9, False, WARN_BG, WARN_FG,
                  wraplength=400, padx=8, pady=6).pack(fill='x', pady=(8, 0))
            # In test mode, clarify that no live provider request or real cost savings occurred.
            if test:
                label(body, 'No provider request or actual savings in this test.', 8, False,
                      CARD, MUTED, wraplength=420).pack(fill='x', pady=(5, 0))
            # Choose appropriate accept button text depending on SDK execution vs. manual copy mode.
            accept = 'Run recommended model' if execute_model else ('Copy model & accept' if after.get('model') else 'Accept recommendation')
            # Set reject button text to confirm keeping the original model.
            reject = 'Keep current model'
        else:
            # Resolve the proposal specific to this non-model finding (compression, redaction, or repo hints).
            selected_proposal=item.get('local_proposal',proposal)
            # Determine what text to show in the large review box: cached answer, or changed rewrite proposal.
            preview = answer if k in cache_kinds else selected_proposal if k in rewrite_kinds and selected_proposal != original else None
            # Show the scrollable review box unless compression comparison already rendered side-by-side prompt boxes.
            if preview and not (is_compression and comparison):
                # Heading above the scrollable preview area explaining what the user is reviewing.
                label(
                    body,
                    'Previous answer — review before using'
                    if k in cache_kinds else 'Review before using',
                    9, True
                ).pack(fill='x', pady=(8, 3))

                # Container frame pairing the preview Text widget and its vertical scrollbar.
                answer_frame = tk.Frame(body, bg=BG)
                # Allow the preview frame to expand both horizontally and vertically inside the card.
                answer_frame.pack(fill='both', expand=True)

                # Multi-line text widget displaying the cached answer or proposed rewrite for careful inspection.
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

                # Vertical scrollbar so long cached answers or rewrites can be read cleanly.
                answer_scroll = ttk.Scrollbar(
                    answer_frame,
                    orient='vertical',
                    command=answer_box.yview
                )

                # Sync scrollbar thumb movements with text-box scrolling.
                answer_box.configure(yscrollcommand=answer_scroll.set)

                # Pack scrollbar on the right and text area on the left.
                answer_scroll.pack(side='right', fill='y')
                answer_box.pack(side='left', fill='both', expand=True)

                # Insert the cached answer or proposed prompt text into the preview box.
                answer_box.insert('1.0', preview)
                # Lock the preview box as read-only so accidental keystrokes cannot alter the preview.
                answer_box.configure(state='disabled')
            # For cache hits with a saved answer, show freshness guidance and mode-specific reuse instructions.
            if k in cache_kinds and answer:
                # Remind the user to check whether context or requirements have changed before reusing an old answer.
                label(body, 'Review freshness, context and changed requirements before using this saved answer.', 9, False, CARD, MUTED, wraplength=420).pack(fill='x', pady=(4, 0))
                # Indicate whether accepting blocks the redundant model call (legacy/reuse mode) or only copies the answer.
                label(body, 'Avoid an additional model call (blocking requested)' if legacy else 'Copy only — this harness may still call the model', 10, True, CARD, TEAL, wraplength=420).pack(fill='x', pady=(8, 0))
                # Set accept button label for reuse vs. clipboard copy.
                accept = 'Accept & reuse' if legacy or execute_reuse else 'Copy cached answer'
            # Similarity/repetition metadata findings only ask the user to acknowledge the match.
            elif k in ('exact_repetition','semantic_similarity'):
                accept = 'Acknowledge match'
            # Pre-tool redundant operation findings offer to block the repeated tool invocation.
            elif tool and k == 'redundant_tool':
                accept = 'Accept & stop tool'
            # Legacy rewrite findings copy the rewrite and request cancellation of the original prompt submission.
            elif legacy and k in rewrite_kinds and preview:
                accept = 'Copy & stop request'
            # Modern transform hooks rewrite the prompt inline without blocking submission.
            elif transform and k in rewrite_kinds and item.get("can_transform",True):
                accept = 'Accept & rewrite'
            # Fallback for non-transform rewrite findings: copy the proposed prompt to clipboard.
            elif preview:
                accept = 'Copy & accept'
            # Generic fallback when no preview text applies.
            else:
                accept = 'Accept recommendation'
            # Use 'Reject' for cache hits and 'Continue with original' for prompt/tool findings.
            reject = 'Reject' if k in cache_kinds else 'Continue with original'
        # Apply the chosen accept label to the primary button.
        acc.configure(text=accept)
        # Apply the chosen reject label to the secondary button.
        rej.configure(text=reject)
        # Force geometry calculation so winfo_reqheight() reflects the newly rendered card contents.
        root.update_idletasks()
        # Cap popup width at 500px (or narrower on small screens with 32px margin).
        width = min(500, root.winfo_screenwidth() - 32)
        # Measure the exact height requested by all packed widgets.
        height = root.winfo_reqheight()
        # Position the popup near the bottom-right corner of the screen with comfortable padding.
        x = max(0, root.winfo_screenwidth() - width - 24)
        y = max(0, root.winfo_screenheight() - height - 64)
        # Apply computed size and bottom-right screen coordinates.
        root.geometry(f'{width}x{height}+{x}+{y}')

    # Bind dropdown selection changes to re-render the card when multiple findings are present.
    if len(items) > 1:
        # Update the selected finding index and redraw the card whenever the user picks a different item.
        def select_finding(_event):
            selected.set(selector.current())
            render()
        # Attach the selection callback to the Tkinter combobox virtual event.
        selector.bind('<<ComboboxSelected>>', select_finding)
    # Perform the initial render for the first (index 0) finding.
    render()
    # Treat clicking the window manager 'X' button as an explicit rejection.
    root.protocol('WM_DELETE_WINDOW', lambda: close('rejected'))
    # No timer: standalone popup stays open until an explicit button or X click.
    # Native blocking hooks remain subject to the AI client's own timeout.
    # If a timeout (e.g., 30s for pre-tool hooks) was requested, auto-close with 'expired' status so the host isn't hung.
    if timeout_ms is not None:root.after(max(1,int(timeout_ms)),lambda:close('expired'))
    # Run the Tkinter event loop until close() destroys the window.
    root.mainloop()
    # Return the final decision dictionary ({'status': ..., 'kind': ...}) to the hook caller.
    return choice

# Re-validate that the current authenticated account/pairing still owns the private local cached answer before reusing it.
def confirm_private(config, payload, prompt, answer):
    # Fail closed (return False) if config loading, server auth check, or cache lookup raises any error.
    try:
        # Reload current on-disk pairing configuration so account/org changes mid-popup are caught.
        current = load()
        # Reject reuse if the paired server/user/org changed since the popup opened.
        if not shared_cache.same_pairing(config, current):
            return False
        # Query `/api/me` to confirm the live token still belongs to the paired user and org.
        me = request('/api/me', config=current, timeout=5)
        # Reject reuse if the live identity or organisation differs from the local pairing record.
        if me.get('id') != current['user']['id'] or me.get('org_id') != current['user'].get('org_id'):
            return False
        # Confirm the locally cached answer for this prompt still matches the answer displayed to the user.
        return auto_cache.find(current, payload, prompt)[0] == answer
    except Exception:
        # Never allow an unverified cache entry on error.
        return False

# Append a privacy-safe diagnostic line to cache_debug.log so hook execution can be audited without leaking prompts.
def trace_hook(kind, message=''):
    # No prompt text, credentials or cached response content in logs.
    # Ignore filesystem errors so logging never breaks hook execution.
    try:
        # Ensure the local AI Receipt cache/log home directory exists before opening the log file.
        auto_cache.HOME.mkdir(parents=True, exist_ok=True)
        # Open the debug trace log in append mode with UTF-8 encoding.
        with (auto_cache.HOME / 'cache_debug.log').open('a', encoding='utf-8') as log:
            # Write timestamp, hook revision tag, event kind, message, and resolved script path.
            log.write(f'{datetime.now()} | HOOK exact-reuse-r2 | {kind} | {message} | {Path(__file__).resolve()}\n')
    except OSError:
        # Silently skip logging if the directory is read-only or unavailable.
        pass


# Look up an exact local cached answer only after verifying the caller's live server identity and pairing.
def local_exact_lookup(config, payload, prompt):
    # Validate the active identity before revealing a locally stored answer.
    # Fail safe (return None) if authentication or local cache reading fails.
    try:
        # Load the latest pairing configuration from disk.
        current = load()
        # Abort if the active config no longer matches the pairing config passed into the hook.
        if not shared_cache.same_pairing(config, current):
            return None
        # Verify the pairing token against `/api/me` so stale/revoked tokens cannot read cached answers.
        me = request('/api/me', config=current, timeout=5)
        # Ensure both user ID and org ID match the local pairing configuration.
        if me.get('id') != current['user']['id'] or me.get('org_id') != current['user'].get('org_id'):
            return None
        # Query the local automatic cache for an exact prompt match.
        answer, score = auto_cache.find(current, payload, prompt)
        # Only return exact hits (score is None) containing non-empty string content.
        return answer if score is None and isinstance(answer, str) and answer.strip() else None
    except Exception:
        # Return None on error so the prompt continues normally to the model.
        return None


# Main hook dispatcher invoked for each AI client lifecycle event (`prompt`, `transform`, `reuse_prompt`, `tool_pre`, `tool_post`, `stop`).
def main(kind,payload,config=None):
    # Record hook entry in the local trace log for debugging hook firing order.
    trace_hook(kind, 'entry')
    # Load config if not injected (e.g., tests), normalize session ID, and read legacy blocking mode flag.
    config=config or load();session=str(payload.get('sessionId') or payload.get('session_id') or 'unknown');legacy=config.get('legacy',False)
    # Handle user prompt lifecycle events (submission, transformation, or dedicated reuse pre-check).
    if kind in ('prompt','transform','reuse_prompt'):
        # Extract the raw prompt string from the hook payload.
        prompt=payload.get('prompt','');
        # Ignore non-string or blank prompts so we never block or analyse empty inputs.
        if not isinstance(prompt,str) or not prompt.strip(): return {}
        # Skip transform popup if the user already rejected reuse for this exact prompt in the preceding submit hook.
        if kind == 'transform' and auto_cache.reuse_rejected(config, payload, prompt):
            return {}
        # Record this submission so a matching stop event later knows which prompt produced the assistant's reply.
        auto_cache.remember_submission(config, payload, prompt)
        # Exact reuse is resolved before compression/routing/metadata analysis.
        # The tested submit hook must return cancellation, not a copy-only offer.
        # Check exact and semantic response caches before doing any optimisation or backend `/api/analyse` call.
        if kind in ('prompt','reuse_prompt'):
            # First check the user's private server-backed cache for an exact match.
            answer = shared_cache.private_lookup(prompt, config, payload)
            # Track which cache tier supplied the answer so revalidation uses the matching source.
            source = 'private-server' if answer is not None else None
            # Fall back to the approved team/organisation shared cache if no private server answer matched.
            if answer is None:
                answer = shared_cache.native_lookup(prompt, config, payload)
                # Mark source as approved-team when a shared team answer is found.
                if answer is not None:
                    source = 'approved-team'
            # Fall back to the authenticated local exact cache if both server tiers missed.
            if answer is None:
                answer = local_exact_lookup(config, payload, prompt)
                # Mark source as private-local when the encrypted/local cache hits.
                if answer is not None:
                    source = 'private-local'
            # If any exact cache tier returned an answer, ask the user whether to reuse it and cancel the remote call.
            if answer is not None:
                # Log which cache tier hit (without logging prompt or answer text).
                trace_hook(kind, 'exact answer found: ' + source)
                # Re-verify authorisation and answer freshness at click time before blocking the prompt.
                def revalidate():
                    # Re-check private server cache with accept=True to record acceptance server-side.
                    if source == 'private-server':
                        current = shared_cache.private_lookup(prompt, config, payload, accept=True)
                    # Re-confirm team-approved entry is still active and authorised.
                    elif source == 'approved-team':
                        current = shared_cache.native_confirm(prompt, config, payload)
                    # Re-verify local exact cache identity and entry match.
                    else:
                        current = local_exact_lookup(config, payload, prompt)
                    # Accept only if the re-verified answer still equals what the user reviewed in the popup.
                    return current == answer
                # Open the blocking-reuse review popup for the exact cached answer.
                choice = popup([{'kind':'exact_response_cache', 'reason':'Complete previous answer found. Accept to reuse and request cancellation.'}],
                               prompt, None, answer, legacy=True, timeout_ms=None, validate_reuse=revalidate)
                # If the user accepted and revalidation succeeded, discard the pending submission and block the model call.
                if choice.get('status') in ('accepted_local_reuse', 'accepted_block_requested', 'accepted_manual') and revalidate():
                    # Remove the pending submission record because no new model response will be generated.
                    auto_cache.discard_submission(payload)
                    # Log that exact cache reuse blocked the redundant model call.
                    trace_hook(kind, 'exact answer accepted; blocking decision returned')
                    # Return both Copilot modern (`continue`/`decision`) and legacy fields to stop prompt execution.
                    return {'continue':False, 'stopReason':'AI Receipt: previous answer reused.', 'decision':'block', 'reason':'AI Receipt: previous answer reused.'}
                # Remember that the user declined reuse so a follow-up transform hook won't re-prompt for this prompt.
                auto_cache.mark_reuse_rejected(config, payload, prompt)
                # Log that the original prompt will proceed to the AI provider.
                trace_hook(kind, 'reuse rejected or no longer authorised; original prompt continues')
                # Return empty dict to fail open and let the prompt proceed normally.
                return {}
            # Log that all exact cache tiers missed before moving on to semantic cache lookup.
            trace_hook(kind, 'no accessible exact answer')
            # Semantic reuse is attempted ONLY after every existing exact path misses.
            # Lazy-import semantic_cache so exact-hit paths avoid loading semantic matching code.
            import semantic_cache
            # Search for the nearest semantically similar saved answer if semantic caching is permitted.
            candidate = semantic_cache.lookup(prompt, config, payload)
            # If a semantic candidate was found, present its similarity score and let the user review it carefully.
            if candidate is not None:
                # Log that a semantic candidate matched.
                trace_hook(kind, 'semantic answer candidate found')
                # Revalidate the semantic cache entry with the backend/local store when the user accepts.
                def revalidate_semantic():
                    return semantic_cache.confirm(prompt, config, payload, candidate)
                # Build a cautious explanation showing cosine similarity and warning that similarity != equivalence.
                reason = (f"Nearest saved answer (cosine similarity {candidate['score']:.3f}). "
                          "Review whether it answers this prompt; similarity does not prove equivalence.")
                # Warn explicitly if no calibrated similarity threshold is configured for this environment.
                if not candidate.get("threshold_configured"):
                    reason += " No calibrated cutoff is configured: the nearest answer may be unrelated."
                # Show the semantic cache review popup with no timeout so the user has time to read the answer.
                choice = popup([{'kind':'semantic_response_cache','reason':reason}],
                               prompt, None, candidate['answer'], legacy=True, timeout_ms=None,
                               validate_reuse=revalidate_semantic)
                # If accepted and confirmed, discard pending submission, record positive feedback, and block the remote call.
                if choice.get('status') in ('accepted_local_reuse','accepted_block_requested','accepted_manual') and revalidate_semantic():
                    # Clear the pending submission since we are reusing an existing answer.
                    auto_cache.discard_submission(payload)
                    # Record acceptance telemetry for semantic cache calibration.
                    semantic_cache.decision(config, candidate, True)
                    # Log semantic reuse acceptance.
                    trace_hook(kind, 'semantic answer accepted; blocking decision returned')
                    # Return blocking decision payload so the host cancels the redundant model request.
                    return {'continue':False, 'stopReason':'AI Receipt: previous answer reused.', 'decision':'block', 'reason':'AI Receipt: previous answer reused.'}
                # Mark reuse rejected so subsequent transform hooks do not re-trigger on this prompt.
                auto_cache.mark_reuse_rejected(config, payload, prompt)
                # Record rejection telemetry so semantic cache thresholds can learn from user feedback.
                semantic_cache.decision(config, candidate, False)
                # Log semantic reuse rejection and let the original prompt proceed.
                trace_hook(kind, 'semantic reuse rejected or no longer authorised; original prompt continues')
                # Allow the prompt to continue to the model.
                return {}
            # Log that no semantic candidate was accessible either.
            trace_hook(kind, 'no accessible semantic answer')
            # Dedicated `reuse_prompt` pre-checks stop here because they only check cache reuse, not optimisation.
            if kind == 'reuse_prompt':
                return {}
        # Resolve the target model from the hook payload first, then fall back to user config if present.
        model=payload.get('model') or config.get('selected_model') or None
        # Discard non-string model values to avoid sending malformed metadata.
        model=model if isinstance(model,str) else None
        # Generate a local prompt-compression proposal using Caveman and capture which engine(s) ran.
        candidate,engines=caveman_proposal(prompt,config)
        # Compute privacy-safe local features (token estimate, sensitivity, optional embedding, compressed proposal).
        meta,proposal=features(prompt,session,model,config.get('semantic',False) and not config.get('matching_consent'),proposal=candidate)
        # Attach optional consented matching metadata (e.g., hashed prompt/simhash) to `meta` without raw text.
        matching_metadata(meta,prompt,config)
        # Native Copilot hook may omit current model, model list and conversation context.
        # Do not assert a complete request from a bare prompt. An explicit supported adapter can supply these fields.
        # Tag the telemetry event with the host platform name.
        meta['platform']='copilot'
        # Only enable model routing analysis when user consented AND the host supplied full model/context fields.
        if config.get('routing_consent') and payload.get('receiptContextComplete') is True and payload.get('model') and isinstance(payload.get('receiptAvailableModels'),list):
            # Mark routing context complete and pass the available model IDs to the backend router.
            meta.update(routing_context_complete=True,routing_consent=True,available_model_ids=payload['receiptAvailableModels'])
            # Include prompt text for routing classification only when non-sensitive, lightweight, and within size cap.
            if not meta['sensitive'] and not meta['context_heavy'] and not meta['attachment_hint'] and len(prompt)<=12000: meta['routing_text']=prompt
        # Initialize fallback cache variables for the legacy post-analysis cache check path.
        answer, score = None, None
        # Track whether an answer came from a shared team cache (affects popup copy and fail-open behavior).
        shared = False
        # Legacy prompt path: check local automatic semantic cache when enabled and prompt contains no sensitive data.
        if kind == 'prompt' and legacy and config.get('cache_enabled') and not meta['sensitive']:
            # Reuse the MiniLM-v2 embedding computed in features() if available.
            embedding = meta['embedding'] if meta['embedding_kind']=='minilm-v2' else None
            # Search local auto-cache when no answer has been resolved yet.
            if answer is None:
                answer, score = auto_cache.find(config, payload, prompt, embedding)
            # Automatic cache must match the local account and workspace; never reuse arbitrary manual records.
            # Suppress exact local hits here because exact local answers are already handled by the authenticated path above.
            if answer is not None and score is None:
                answer = None  # exact local answers must use the authenticated path above
            # Record cache eligibility in metadata when a candidate was found.
            if answer is not None:
                meta['cache_eligible'] = True
            # Record whether an exact cache hit occurred (always False here due to guard above).
            meta['cache_hit'] = answer is not None and score is None
            # Record the semantic similarity score (if any) in analytics metadata.
            meta['semantic_cache_score'] = score
        # Read the host-wrapped transformed prompt (present only in `transform` hook events).
        transformed=payload.get('transformedPrompt')
        # Check whether the compressed/redacted proposal can be spliced cleanly back into `transformedPrompt`.
        can_transform=kind=='transform' and rewrite_transformed(prompt,transformed,proposal) is not None
        # Store per-finding rewritten prompt strings for inline replacement on `transform` acceptance.
        local_rewrites={}
        # Send privacy-safe metadata to the AI Receipt backend to receive optimisation findings.
        try:
            # Post metadata to `/api/analyse` with an 8-second timeout so hooks stay responsive.
            result=request('/api/analyse',meta,config,timeout=8)
        except Exception:
            # Fail open on backend/network errors unless a shared-cache finding still needs local presentation.
            if not shared: return {}
            # Continue with an empty backend result when presenting a locally known shared hit.
            result={}
        # Extract the list of optimisation findings returned by the backend.
        items=result.get('findings',[])
        # When a fallback legacy cache answer exists, keep or synthesize cache findings so the user can review that answer.
        if answer and kind in ('prompt', 'transform'):

            # Filter backend findings down to cache-reuse findings only.
            cache_items = [
                item for item in items
                if item['kind'] in (
                    'exact_response_cache',
                    'semantic_response_cache'
                )
            ]

            # If the backend didn't emit a cache finding for an exact local hit, construct a synthetic exact-cache card.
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

            # Use backend cache findings if present, otherwise synthesize an exact or semantic reuse finding.
            items = cache_items or [{'kind':'semantic_response_cache' if score is not None else 'exact_response_cache','reason':'A previous answer was found. Review before reuse.'}]
            # Override copy/reason when the hit originated from an approved shared team cache.
            if shared:
                items = [dict(next((i for i in cache_items if i['kind']=='exact_response_cache'), {}), kind='exact_response_cache', reason='Approved team answer found. Check that it fits your current conversation before reusing.')]


        else:
            # Strip server-returned cache findings when no actual cached answer text is available locally to preview.
            items = [
                item for item in items
                if item['kind'] not in (
                    'exact_response_cache',
                    'semantic_response_cache'
                )
            ]       
        # If no cached answer matched and the prompt has no sensitive data, look up local Git workspace context hints.
        if not answer and kind in ('prompt','transform') and not meta['sensitive']:
            # Protect hook latency by treating workspace context lookup errors as non-fatal (no repo hints).
            try: repo=repository_proposal(config,payload,prompt)
            except Exception: repo=None
            # Attach a local repository_context finding when relevant file/symbol hints were found.
            if repo:
                # Compute an inline transformedPrompt rewrite if running in `transform` hook mode.
                rewrite=rewrite_transformed(prompt,transformed,repo) if kind=='transform' else None
                # Save the spliced rewrite so we can return `modifiedTransformedPrompt` if accepted.
                local_rewrites['repository_context']=rewrite
                # Append the repository-context optimisation finding to the popup list.
                items.append({'kind':'repository_context','reason':'Relevant file and symbol hints were retrieved from your local Git workspace. They may reduce exploration; actual token savings are unknown.','local_proposal':repo,'can_transform':rewrite is not None})
        # Annotate compression and redaction findings with engine details and inline rewrite availability.
        for item in items:
            # Only prompt_compression and redaction share the local proposal rewrite pipeline.
            if item['kind'] in ('prompt_compression','redaction'):
                # Append the compression engine name(s) and an estimate disclaimer to the reason text.
                if item['kind']=='prompt_compression':
                    item['reason'] += ' Engine: ' + (' + '.join(engines) if engines else 'Caveman') + '. Savings are estimates.'
                # Record whether this finding can be applied via inline prompt transformation.
                item['can_transform']=can_transform
                # Precompute the spliced prompt text for transform mode, or None when clipboard copy is used.
                local_rewrites[item['kind']]=rewrite_transformed(prompt,transformed,proposal) if can_transform else None
        # Advisory findings remain on the dashboard. Interrupt only for actionable, substantial opportunities.
        def worth_interrupting(item):
            # Inspect the finding kind to decide whether it merits interrupting the user with a popup.
            kind=item.get('kind')
            # Redaction, response cache hits, and model switch recommendations are always actionable.
            if kind in ('redaction','exact_response_cache','semantic_response_cache','model_switch'): return True
            # Repetition/similarity analytics stay silent on the dashboard because they don't carry a direct action.
            if kind in ('exact_repetition','semantic_similarity'): return False  # metadata-only findings remain on dashboard
            # Only interrupt for compression when an engine actually shortened the prompt and saved >0 tokens.
            if kind=='prompt_compression':
                # Read baseline input tokens and estimated token savings from backend comparison or local feature stats.
                comp=item.get('comparison') or {}; before=(comp.get('before') or {}).get('input') or meta.get('tokens',0)
                # Compute saved input tokens, falling back to local uncompressed minus compressed token count.
                saved=comp.get('potential_input_tokens_saved',meta.get('tokens',0)-meta.get('compressed_tokens',0)) or 0
                # Confirm an active compression engine produced a strictly smaller, changed prompt.
                return bool(engines) and proposal!=prompt and before>0 and saved>0
            # Show repository_context only if a non-empty local proposal was attached.
            if kind=='repository_context': return bool(item.get('local_proposal'))
            # Ignore any unknown or purely informational finding types.
            return False
        # Filter findings down to only those worth interrupting the user for.
        items=[i for i in items if worth_interrupting(i)]
        # If no actionable findings remain, log to stderr and fail open so the prompt proceeds unimpeded.
        if not items:
            print('AI Receipt: no optimisation findings', file=sys.stderr)
            return {}
        # Display the review popup for the actionable findings and await the user's explicit decision.
        choice = popup(
                items,
                prompt,
                proposal,
                answer,
                legacy=legacy and kind == 'prompt',
                currency=result.get('currency_inr'),
                transform=(
                    kind == 'transform'
                    and any(x.get('can_transform') for x in items)
                ),
                timeout_ms=None,
                **({'validate_reuse': lambda: shared_cache.native_confirm(prompt, config, payload) == answer} if shared else {'validate_reuse': lambda: confirm_private(config,payload,prompt,answer)} if answer else {})
            )
    else:
        # Non-prompt lifecycle events (`stop`, `tool_pre`, `tool_post`): capture answers on stop and check tool redundancy.
        if kind == 'stop':
            # Capture completed standalone assistant responses into the local cache when eligible.
            try:
                # Attempt local transcript capture and print status diagnostics to stderr.
                if auto_cache.capture(config, payload):
                    print('AI Receipt: approved or private eligible answer saved', file=sys.stderr)
                elif config.get('auto_cache'):
                    print('AI Receipt: no eligible completed standalone transcript to cache', file=sys.stderr)
            except Exception:
                # Never allow transcript-capture failures to break the AI client's stop hook.
                print('AI Receipt: local capture failed; continuing', file=sys.stderr)
        # Extract tool name, arguments, and output/error values across both camelCase and snake_case hook schemas.
        name=payload.get('toolName') or payload.get('tool_name') or 'unknown';args=payload.get('toolArgs',payload.get('tool_input'));result_value=payload.get('toolResult',payload.get('tool_response',payload.get('error')))
        # Build privacy-safe hashed tool/stop metadata (never sending raw tool args or outputs to the server).
        meta={'kind':kind,'session':fingerprint(session),'tool':str(name)[:180] if kind.startswith('tool_') else None,'hash':fingerprint([name,args]) if kind.startswith('tool_') else None,'result_hash':fingerprint(result_value) if result_value is not None else None}
        # Send the tool/stop event metadata to `/api/tool` to check for repeated tool operations.
        result=request('/api/tool',meta,config,timeout=4);items=result.get('findings',[])
        # Exit early with an empty response if no tool findings were raised.
        if not items: return {}
        # Show the popup with a 30-second timeout on tool hooks so pre-tool execution never stalls indefinitely.
        choice=popup(items,tool=kind=='tool_pre',timeout_ms=30000)
    # Report the user's accept/reject/expired decision back to `/api/decision` for analytics and audit logging.
    try:
        # Collect backend IDs of findings matching the kind the user acted on.
        selected=[i['id'] for i in items if i.get('id') and i['kind']==choice['kind']]
        # If the user dismissed or timed out, mark all displayed findings with that status.
        if choice['status'] in ('rejected','expired'):
            ids=[i['id'] for i in items if i.get('id')]
            if ids: request('/api/decision',{'ids':ids,'decision':choice['status']},config,timeout=2)
        else:
            # Record the accepted status for the selected finding(s) and mark any unselected alternatives as rejected.
            if selected: request('/api/decision',{'ids':selected,'decision':choice['status']},config,timeout=2)
            rest=[i['id'] for i in items if i.get('id') and i['id'] not in selected]
            if rest: request('/api/decision',{'ids':rest,'decision':'rejected'},config,timeout=2)
    # Ignore telemetry reporting failures so the hook decision still returns to the host client.
    except Exception: pass
    # For modern `transform` hooks, return the rewritten prompt string when the user chose "Accept & rewrite".
    if kind=='transform' and choice['status']=='accepted_transform_requested' and local_rewrites.get(choice['kind']): return {'modifiedTransformedPrompt':local_rewrites[choice['kind']]}
    # For legacy prompt hooks reusing a cached answer, discard pending submission and instruct host to block the call.
    if kind == 'prompt' and legacy and choice['kind'] in ('exact_response_cache', 'semantic_response_cache') and answer and choice['status'] in ('accepted_local_reuse', 'accepted_block_requested'):
        auto_cache.discard_submission(payload)
        return {'continue':False, 'stopReason':'AI Receipt: cached answer copied; cancellation requested.', 'decision':'block', 'reason':'AI Receipt: cached answer copied; cancellation requested.'}
    # Handle explicit block requests from either legacy prompt rewrites or pre-tool redundant-operation denials.
    if choice['status']=='accepted_block_requested':
        # Block the legacy prompt submission so the user can manually paste the copied optimised prompt.
        if kind=='prompt' and legacy and choice['kind'] in ('prompt_compression','redaction','repository_context'): return {'decision':'block','reason':'AI Receipt: user requested optimisation. Review and resubmit manually.', 'continue':False,'stopReason':'AI Receipt: user requested optimisation. Review and resubmit manually.'}
        # Deny a redundant `tool_pre` operation using either legacy `hookSpecificOutput` or flat permission schema.
        if kind=='tool_pre' and choice['kind']=='redundant_tool':
            if legacy: return {'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'deny','permissionDecisionReason':'User declined repeated operation'}}
            return {'permissionDecision':'deny','permissionDecisionReason':'User declined repeated operation'}
    # Default fail-open return: empty JSON object lets the AI client proceed normally.
    return {}
# CLI entrypoint invoked by the host AI client: reads JSON payload from stdin, runs main(), and prints JSON to stdout.
if __name__=='__main__':
    # Wrap the entire hook lifecycle in try/except so any unexpected error fails open with `{}`.
    try:
        # Default to None so main() loads the standard config unless CLI flags override legacy mode.
        cfg=None
        # Optional second CLI argument (`legacy` or `modern`) explicitly overrides the hook schema mode in config.
        if len(sys.argv)>2 and sys.argv[2] in ('legacy','modern'):
            cfg=load();cfg['legacy']=sys.argv[2]=='legacy'
        # Invoke main() with the hook event kind (argv[1]), parsed stdin JSON payload, and optional config override.
        output=main(sys.argv[1],json.load(sys.stdin),cfg)
    # Catch any unhandled exception, report only its exception class name to stderr (never prompt text), and fail open.
    except Exception as exc: output={}; print('AI Receipt hook failed: '+type(exc).__name__+'; continuing.',file=sys.stderr)
    # Always write valid JSON to stdout so the host hook runner parses the decision cleanly.
    print(json.dumps(output))
