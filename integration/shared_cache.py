# ==============================================================================
# File: integration/shared_cache.py
# What this file does in our project:
#   Manages team-shared answer caching, native editor hook answer reuse, and
#   private per-account answer caching between the local client and the server.
# What it is responsible for:
#   - Checking prompt/context eligibility and ensuring no secrets are leaked.
#   - Looking up and confirming cached answers for both SDK and native hooks.
#   - Showing interactive Tkinter/popup review dialogs before sharing answers.
#   - Enforcing account-pairing consistency so cached data never crosses accounts.
# ==============================================================================

"""Account-approved team publication and native hook answer reuse."""
# Import regex module to validate context names and detect conversational references.
import re
# Import fingerprint helper to hash prompts consistently without sending raw text on lookup.
from analysis_rules import fingerprint
# Import HTTP request helper and local device pairing config loader.
from client import request, load
# Import SECRET regex pattern so prompts or answers containing secrets are never cached.
from features import SECRET


# Validate whether a prompt and context meet safety and consent rules for shared caching.
def eligible(prompt, cfg, context):
    # Return True only if matching consent is enabled, prompt is a non-empty secret-free string,
    # and context is a safe identifier matching the allowed character/length pattern.
    return bool(cfg.get('matching_consent') and isinstance(prompt, str)
                and prompt.strip() and not SECRET.search(prompt)
                and isinstance(context, str)
                and re.fullmatch(r'[a-zA-Z0-9._/-]{1,120}', context))


# Build the JSON payload used for cache lookup and publication requests.
def payload(prompt, context):
    # Package the hashed prompt fingerprint, context namespace, and explicit consent flag.
    return dict(fingerprint=fingerprint(prompt), context=context, consent=True)


# Internal helper that queries a cache reuse endpoint and extracts a valid cached answer.
def _lookup(path, prompt, cfg, context):
    # Abort early without making a network request if eligibility checks fail.
    if not eligible(prompt, cfg, context):
        # Return None to signal a cache miss or ineligible prompt.
        return None
    # Guard the remote HTTP call so transient network or server errors fail open.
    try:
        # Send the fingerprint lookup payload to the specified backend endpoint.
        r = request(path, payload(prompt, context), cfg)
        # Extract the returned answer text if present in the JSON response.
        answer = r.get('answer')
        # Return the answer only when the server marks a cache hit with non-empty text.
        return answer if r.get('hit') and isinstance(answer, str) and answer.strip() else None
    # Catch any request or parsing exception so caching errors never break the user's workflow.
    except Exception:
        # Return None on failure to treat it cleanly as a cache miss.
        return None


# Public SDK entry point to check whether an approved team answer exists for a prompt.
def lookup(prompt, cfg, context):
    # Delegate to the shared lookup helper using the SDK reuse endpoint.
    return _lookup('/api/sdk/reuse', prompt, cfg, context)


# Confirm and record acceptance of a previously displayed SDK team answer.
def confirm(prompt, cfg, context):
    # Re-read current pairing before accepting a previously displayed answer.
    # Safely load the latest local config to ensure the pairing has not changed since lookup.
    try:
        # Read the current pairing configuration from disk.
        current = load()
        # Reject confirmation if the server URL or auth token changed (e.g., user switched accounts).
        if (current.get('url'), current.get('token')) != (cfg.get('url'), cfg.get('token')):
            # Return None so an answer from an old pairing is never accepted.
            return None
        # Reject confirmation if the user turned off matching consent in the meantime.
        if not current.get('matching_consent'):
            # Return None when consent is no longer active.
            return None
    # Fail safely if the config file cannot be read or parsed.
    except Exception:
        # Return None if config verification fails.
        return None
    # Notify the server that the user accepted the cached answer for this prompt.
    return _lookup('/api/sdk/reuse/accept', prompt, current, context)


# Show the review popup dialog letting the user inspect a cached team answer before reusing it.
def review_reuse(prompt, answer):
    # Lazily import popup from hook to avoid circular imports at module load time.
    from hook import popup
    # Display the reuse confirmation UI with the original prompt and proposed team answer.
    choice = popup([{'kind': 'exact_response_cache',
                     'reason': 'An approved team answer was found. Review it before reuse.'}],
                   original=prompt, answer=answer, execute_reuse=True)
    # Return True only if the user explicitly clicked to accept the manual reuse.
    return choice.get('status') == 'accepted_manual'


# Open a standalone Tkinter confirmation window asking the user to approve sharing an answer with their team.
def review_publication(prompt, answer, hours):
    # Lazily import tkinter so headless/non-GUI flows do not require Tk until publication review.
    import tkinter as tk
    # Import themed Tk widgets for consistent dialog styling.
    from tkinter import ttk
    # Create the top-level Tk dialog window.
    root = tk.Tk()
    # Set the window title to clarify what action the user is approving.
    root.title('AI Receipt — Approve team sharing')
    # Set an initial window size large enough to read both prompt and answer comfortably.
    root.geometry('600x500')
    # Keep the approval window above other windows so the user notices it immediately.
    root.attributes('-topmost', True)
    # Track the user's decision; defaults to False so closing the window never shares accidentally.
    approved = False
    # Display the main question showing how many hours the answer will be shared.
    ttk.Label(root, text=f'Share this exact answer with your team for {hours} hours?', wraplength=550).pack(padx=12, pady=12)
    # Display safety guidance reminding the user not to share confidential or repo-dependent answers.
    ttk.Label(root, text='Approve only if non-confidential, standalone, accurate without conversation or repository context, and safe for every authorised team member.', wraplength=550).pack(padx=12, pady=6)
    # Create a container frame to hold the scrollable prompt/answer preview box.
    frame = ttk.Frame(root)
    # Pack the frame so it expands to fill available vertical and horizontal space.
    frame.pack(fill='both', expand=True, padx=12, pady=8)
    # Create a word-wrapped text widget to display the prompt and answer content.
    text = tk.Text(frame, wrap='word')
    # Add a vertical scrollbar linked to the text widget's y-view.
    scroll = ttk.Scrollbar(frame, orient='vertical', command=text.yview)
    # Connect the text widget's scroll position back to the scrollbar thumb.
    text.configure(yscrollcommand=scroll.set)
    # Pack the scrollbar on the right edge so it spans the full height of the text area.
    scroll.pack(side='right', fill='y')
    # Pack the text widget on the left so it fills the remaining frame space.
    text.pack(side='left', fill='both', expand=True)
    # Insert the formatted prompt and answer text at the beginning of the preview box.
    text.insert('1.0', 'Prompt:\n' + prompt + '\n\nAnswer:\n' + answer)
    # Make the text widget read-only so the user cannot accidentally edit the previewed content.
    text.configure(state='disabled')
    # Define a local callback to record the user's decision and close the window.
    def close(value):
        # Allow modifying the outer `approved` flag from inside this nested handler.
        nonlocal approved
        # Store whether the user approved or declined sharing.
        approved = value
        # Close and destroy the Tkinter window to exit mainloop.
        root.destroy()
    # Create a bottom frame to hold the action buttons side by side.
    buttons = ttk.Frame(root)
    # Pack the button container with vertical padding.
    buttons.pack(pady=12)
    # Add the decline button that sets approved=False and closes the dialog.
    ttk.Button(buttons, text='Do not share', command=lambda: close(False)).pack(side='left', padx=8)
    # Add the approve button that sets approved=True and closes the dialog.
    ttk.Button(buttons, text='Approve sharing', command=lambda: close(True)).pack(side='left', padx=8)
    # Treat clicking the window's close ('X') button the same as declining to share.
    root.protocol('WM_DELETE_WINDOW', lambda: close(False))
    # Start the Tkinter event loop and block until the user chooses or closes the window.
    root.mainloop()
    # Return the final boolean approval decision.
    return approved


# Publish an approved prompt/answer pair to the team shared cache with a bounded lifetime.
def publish(prompt, answer, cfg, context, hours, review=None, endpoint='/api/sdk/publish'):
    # Verify prompt eligibility, valid non-empty answer within 16 KB, and absence of secrets in the answer.
    if not eligible(prompt, cfg, context) or not isinstance(answer, str) or not answer.strip() or len(answer) > 16000 or SECRET.search(answer):
        # Return False without publishing if any validation or secret check fails.
        return False
    # Enforce that lifetime hours is strictly an int (not bool) between 1 and 720 hours (30 days).
    if type(hours) is not int or not 1 <= hours <= 720:
        # Raise a descriptive error so callers know the permitted retention range.
        raise ValueError('Choose a publication lifetime of 1–720 hours')
    # Require explicit human approval from either the custom review callback or the default Tk dialog.
    if (review or review_publication)(prompt, answer, hours) is not True:
        # Return False if the user declined or closed the review dialog.
        return False
    # Re-load the current pairing config right before uploading to catch any mid-review disconnect/switch.
    current = load()
    # Abort if the URL, token, or matching consent changed while the user was reviewing.
    if (current.get('url'), current.get('token')) != (cfg.get('url'), cfg.get('token')) or not current.get('matching_consent'):
        # Return False so stale or revoked credentials are never used to publish.
        return False
    # Construct the base payload with prompt fingerprint, context, and consent.
    data = payload(prompt, context)
    # Attach the answer text and approved retention duration to the upload payload.
    data.update(answer=answer, lifetime_hours=hours)
    # Send the publish request and return True if the server returned a created record ID.
    return bool(request(endpoint, data, current).get('id'))


# Only account-approved, standalone answers use this namespace. It is not
# a wildcard for repo-specific or conversational context.
# Fixed context namespace used exclusively for native editor hook standalone answers.
NATIVE_CONTEXT = 'copilot-reviewed-standalone-v1'
# Default retention period (7 days = 168 hours) for native hook published answers.
NATIVE_SHARE_HOURS = 168  # same seven-day retention as the original local cache

# Check whether a native editor hook prompt/event is safe and eligible for team-shared reuse.
def native_eligible(prompt, cfg, event):
    # Require base eligibility, cache enabled, explicit auto_share_answers opt-in, short length (<=1200),
    # no conversational/workspace-relative phrasing, and no attached files/references/subagent IDs.
    return bool(eligible(prompt, cfg, NATIVE_CONTEXT) and cfg.get('cache_enabled')
                and cfg.get('auto_share_answers') is True
                and len(prompt) <= 1200
                and not re.search(r'\b(previous|above|conversation|history|attached|this file|this repo|my file|my repo|our repo|our project|current workspace|current file|my account|our company)\b', prompt, re.I)
                and not any(event.get(k) for k in ('attachments', 'references', 'files',
                    'agent_id', 'agentId', 'parent_agent_id', 'parentAgentId')) )

# Look up a team-shared cached answer for a native editor hook event.
def native_lookup(prompt, cfg, event):
    # Skip lookup immediately if the prompt or event does not qualify as standalone/safe.
    if not native_eligible(prompt, cfg, event):
        # Return None to indicate no team cache lookup was performed.
        return None
    # Query the native hooks reuse endpoint using the fixed standalone namespace.
    return _lookup('/api/hooks/reuse', prompt, cfg, NATIVE_CONTEXT)

# Confirm acceptance of a team-shared answer retrieved during a native editor hook.
def native_confirm(prompt, cfg, event):
    # Ensure the prompt and event still satisfy standalone native eligibility rules.
    if not native_eligible(prompt, cfg, event):
        # Return None if eligibility fails.
        return None
    # Re-verify the active account pairing from disk before recording acceptance.
    try:
        # Load the latest pairing config.
        current = load()
        # Abort if the account, org, URL, or token changed since lookup.
        if not same_pairing(cfg, current):
            # Return None to avoid cross-account confirmation.
            return None
        # Re-check native eligibility against the freshly loaded config flags.
        if not native_eligible(prompt, current, event):
            # Return None if settings like cache_enabled or auto_share_answers were turned off.
            return None
    # Catch config read/validation errors safely.
    except Exception:
        # Return None so confirmation errors never disrupt the hook.
        return None
    # Record acceptance on the server via the hooks reuse accept endpoint.
    return _lookup('/api/hooks/reuse/accept', prompt, current, NATIVE_CONTEXT)

# Publish a native hook prompt/answer pair to the team cache when account-level auto-sharing is enabled.
def native_publish(prompt, answer, cfg, event, review=None):
    # Verify native eligibility and confirm auto_share_answers is strictly True.
    if not native_eligible(prompt, cfg, event) or cfg.get('auto_share_answers') is not True:
        # Return False when native team publication is not permitted.
        return False
    # An explicitly accepted account-level policy replaces per-answer review.
    # The same authenticated pairing must still be active at publication time.
    # Validate the answer is a non-empty string within 16 KB and contains no detected secrets.
    if not isinstance(answer, str) or not answer.strip() or len(answer) > 16000 or SECRET.search(answer):
        # Return False to prevent publishing empty, oversized, or sensitive answers.
        return False
    # If an optional per-answer review callback was supplied, require it to return True.
    if review is not None and review(prompt, answer, NATIVE_SHARE_HOURS) is not True:
        # Return False if the review callback rejected publication.
        return False
    # Reload the current config to verify the active pairing immediately before upload.
    current = load()
    # Ensure the pairing identity, auto-share opt-in, and eligibility still hold.
    if not same_pairing(cfg, current) or current.get('auto_share_answers') is not True or not native_eligible(prompt, current, event):
        # Return False if account pairing or consent changed in the meantime.
        return False
    # Build the upload payload with the prompt fingerprint and native standalone context.
    data = payload(prompt, NATIVE_CONTEXT)
    # Include the answer body and the 7-day retention window.
    data.update(answer=answer, lifetime_hours=NATIVE_SHARE_HOURS)
    # POST to the hooks publish endpoint with an 8-second timeout and return True if an ID is returned.
    return bool(request('/api/hooks/publish', data, current, timeout=8).get('id'))


# Verify that two config dicts represent the exact same server URL, token, org, and user ID.
def same_pairing(a, b):
    """Do not use an answer after disconnect/account switch, even on the same email."""
    # Helper to extract the canonical pairing identity tuple from a config dict.
    def identity(c):
        # Safely read the nested user dictionary (defaulting to empty if missing).
        user = c.get('user') or {}
        # Combine URL, auth token, org_id, and user id so any switch invalidates the match.
        return (c.get('url'), c.get('token'), user.get('org_id'), user.get('id'))
    # Require a non-empty token in `a` and an exact identity match with `b`.
    return bool(a.get('token') and identity(a) == identity(b))


# Private automatic capture is separate from organisation sharing approval.
# Check whether a prompt/event qualifies for private (user/account-only) automatic answer reuse.
def private_eligible(prompt, cfg, event):
    # Require a valid token, private_reuse_enabled (default True), non-empty secret-free prompt,
    # and no file attachments, references, or subagent identifiers in the hook event.
    return bool(cfg.get('token') and cfg.get('private_reuse_enabled', True) and isinstance(prompt, str) and prompt.strip()
                and not SECRET.search(prompt) and not any(event.get(k) for k in
                    ('attachments', 'references', 'files', 'agent_id', 'agentId', 'parent_agent_id', 'parentAgentId')))

# Look up (or accept) a privately cached answer for the current user's pairing.
def private_lookup(prompt, cfg, event, accept=False):
    # Skip the network call if the prompt or event is not eligible for private caching.
    if not private_eligible(prompt, cfg, event):
        # Return None to indicate no private cache lookup occurred.
        return None
    # Protect config loading and network lookup so failures never interrupt the hook.
    try:
        # Reload current config to verify pairing identity before requesting private data.
        current = load()
        # Abort if the user disconnected or switched accounts since cfg was read.
        if not same_pairing(cfg, current):
            # Return None so private answers never leak across accounts.
            return None
        # Choose the reuse check route or the acceptance confirmation route based on `accept`.
        route = '/api/hooks/private/reuse' + ('/accept' if accept else '')
        # Send only the prompt fingerprint to the server with a 5-second timeout.
        r = request(route, {'fingerprint': fingerprint(prompt)}, current, timeout=5)
        # Extract the cached answer string from the server response.
        answer = r.get('answer')
        # Return the answer only if the server reported a hit with non-empty text.
        return answer if r.get('hit') and isinstance(answer, str) and answer.strip() else None
    # Catch any I/O, network, or JSON error gracefully.
    except Exception:
        # Return None to treat errors as a cache miss.
        return None

# Store a prompt fingerprint and answer in the user's private cache for future reuse.
def private_publish(prompt, answer, cfg, event):
    # Ensure prompt is private-eligible and the answer is a non-empty string with no secrets.
    if not private_eligible(prompt, cfg, event) or not isinstance(answer, str) or not answer.strip() or SECRET.search(answer):
        # Return False without uploading if validation or secret scanning fails.
        return False
    # Reload the local pairing config immediately before uploading.
    current = load()
    # Verify the pairing has not changed since the hook started.
    if not same_pairing(cfg, current):
        # Return False to prevent publishing under a different pairing.
        return False
    # Publish the fingerprint and answer to the private cache endpoint and return True if created.
    return bool(request('/api/hooks/private/publish', {'fingerprint': fingerprint(prompt), 'answer': answer}, current, timeout=8).get('id'))
