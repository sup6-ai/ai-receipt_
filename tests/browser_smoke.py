# ==============================================================================
# File: tests/browser_smoke.py
# What this file does in our project:
#   Runs an optional end-to-end browser smoke test using Playwright and Chromium
#   against a real local FastAPI/Uvicorn backend backed by a temporary SQLite DB.
# What it is responsible for:
#   1. Starting an isolated backend server on localhost port 8765.
#   2. Driving the web dashboard UI through organisation signup, member invite,
#      budget configuration, and invited-member onboarding in a real browser.
#   3. Sending synthetic prompt-analysis, user-decision, and OTel trace data
#      via the API and verifying the Receipts, Optimisation, and Organisation views.
# ==============================================================================
"""Optional browser end-to-end smoke test; uses synthetic metadata, not live Copilot.
Requires playwright and Chromium. Run with `python tests/browser_smoke.py`.
"""
# Import standard-library modules for OS env vars, sys.path, temp dirs, server subprocess,
# polling delays, JSON encoding/decoding, HTTP requests, and finding the browser binary.
import os,sys,tempfile,subprocess,time,json,urllib.request,shutil
# Import Path for clean, cross-platform filesystem path handling.
from pathlib import Path
# Import Playwright's synchronous API to launch and drive a headless Chromium browser.
from playwright.sync_api import sync_playwright
# Compute the repository root directory (one level above tests/) so we can locate integration/ and backend/.
ROOT=Path(__file__).resolve().parents[1]
# Add the integration/ directory to sys.path so we can import the local feature-extraction module.
sys.path.insert(0,str(ROOT/'integration'))
# Import the features() helper that builds privacy-preserving prompt metadata without raw prompt text.
from features import features

# Main entry point that spins up a disposable backend, runs the browser walkthrough, and cleans up.
def main():
    # Create an isolated temporary directory so the smoke test database never touches real project data.
    with tempfile.TemporaryDirectory() as d:
        # Base URL where the temporary Uvicorn server will listen for HTTP and browser requests.
        base='http://127.0.0.1:8765'
        # Build a clean environment pointing DATABASE_URL to a temp SQLite file and PYTHONPATH to backend/.
        env=os.environ|{'DATABASE_URL':'sqlite:///'+str(Path(d)/'smoke.db'),'PYTHONPATH':str(ROOT/'backend')}
        # Remove REDIS_URL so the backend runs purely in-memory/SQLite without needing an external Redis server.
        env.pop('REDIS_URL',None)
        # Launch the FastAPI app via Uvicorn as a background subprocess in backend/, silencing its console output.
        p=subprocess.Popen([sys.executable,'-m','uvicorn','main:app','--host','127.0.0.1','--port','8765'],cwd=ROOT/'backend',env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        # Helper function to send JSON HTTP requests (GET when body is None, POST otherwise) to the test server.
        def api(path,body=None,token=None):
            # Default JSON content-type header required by our FastAPI endpoints.
            headers={'Content-Type':'application/json'}
            # Attach the bearer token when calling authenticated device or user routes.
            if token:
                headers['Authorization']='Bearer '+token
            # Construct the urllib Request object with serialized JSON body if provided.
            req=urllib.request.Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
            # Send the HTTP request with a 10-second timeout and parse the JSON response.
            with urllib.request.urlopen(req,timeout=10) as r:
                return json.load(r)
        # Ensure the Uvicorn child process is always terminated when the test finishes or fails.
        try:
            # Poll the health endpoint up to 100 times (10 seconds total) until the server is ready.
            for _ in range(100):
                # Attempt a health check; break out of the wait loop once the server responds.
                try:
                    api('/api/health')
                    break
                # Ignore startup connection errors while Uvicorn is still initializing.
                except Exception:
                    time.sleep(.1)
            # If the loop finished all 100 retries without breaking, abort because the backend failed to start.
            else:
                raise RuntimeError('Test server failed to start')
            # Start a Playwright browser session to simulate real user interactions in Chromium.
            with sync_playwright() as pw:
                # Locate an already-installed Chromium or Google Chrome executable on PATH if present.
                executable=shutil.which('chromium') or shutil.which('google-chrome')
                # Launch Chromium headlessly (adding --no-sandbox when using a system browser binary).
                browser=pw.chromium.launch(executable_path=executable,args=['--no-sandbox'] if executable else [],headless=True)
                # Open the primary browser tab at desktop viewport dimensions for the organisation owner.
                page=browser.new_page(viewport={'width':1280,'height':900})
                # Collect any uncaught JavaScript runtime errors so we can fail the test if the frontend crashes.
                errors=[]
                # Register a pageerror listener that records any frontend exception string.
                page.on('pageerror',lambda err:errors.append(str(err)))
                # Navigate to the hosted frontend served by our backend.
                page.goto(base)
                # Switch the auth form into "New organisation" registration mode.
                page.get_by_role('button',name='New organisation').click()
                # Fill in the owner's full name.
                page.get_by_label('Full name').fill('Owner')
                # Fill in the owner's email address.
                page.get_by_label('Email').fill('owner@example.com')
                # Fill in a valid 12+ character password for the new account.
                page.get_by_label('Password (12+ characters for new accounts)').fill('owner-password-123')
                # Name the new organisation being created.
                page.get_by_label('Organisation name').fill('Demo Team')
                # Submit the registration form to create the org and log in.
                page.get_by_role('button',name='Create account').click()
                # Wait for the Overview heading to render, confirming login succeeded.
                page.get_by_role('heading',name='Overview',exact=True).wait_for()
                # Wait for the "Model calls" summary metric card to appear on the dashboard.
                page.get_by_text('Model calls',exact=True).first.wait_for()
                # Log progress for this phase of the smoke test.
                print('Browser: registration and dashboard PASS')
                # Open the Members management tab as the organisation owner.
                page.get_by_role('button',name='Members',exact=True).click()
                # Enter the email address of the engineer we want to invite.
                page.get_by_label('Member email').fill('engineer@example.com')
                # Assign the invited member to the Engineering department.
                page.get_by_label('Department',exact=True).first.fill('Engineering')
                # Assign the invited member to the Platform team.
                page.get_by_label('Team',exact=True).first.fill('Platform')
                # Generate the single-use invitation link/code.
                page.get_by_role('button',name='Create invitation').click()
                # Wait for confirmation that the invitation was created on the backend.
                page.get_by_text('Invitation created.',exact=False).wait_for()
                # Read the generated invitation code from the UI input box so a second user can accept it.
                code=page.locator('.invite input').input_value()
                # Verify that an invitation code string was actually produced.
                assert code
                # Navigate to the Configuration tab to adjust org-wide budget preferences.
                page.get_by_role('button',name='Configuration').click()
                # Set the monthly estimated consumption budget to 100 USD.
                page.get_by_label('Monthly estimated consumption budget (USD)').fill('100')
                # Persist the updated configuration to the backend.
                page.get_by_role('button',name='Save preferences').click()
                # Wait for the "Saved." confirmation indicator.
                page.get_by_text('Saved.',exact=True).wait_for()
                # Log progress for invitation and configuration checks.
                print('Browser: team invitation and business settings PASS')
                # Open a second browser tab representing the invited engineer accepting the invite.
                member=browser.new_page()
                # Visit the invite URL containing the invitation token in the query string.
                member.goto(base+'/?invite='+code)
                # Fill in the engineer's name.
                member.get_by_label('Full name').fill('Engineer')
                # Fill in the invited engineer's email (must match the invite).
                member.get_by_label('Email').fill('engineer@example.com')
                # Set a password for the new member account.
                member.get_by_label('Password (12+ characters for new accounts)').fill('engineer-password-123')
                # Submit the invite acceptance form to register the member account.
                member.get_by_role('button',name='Create account').click()
                # Wait for the Overview dashboard to load for the newly joined member.
                member.get_by_role('heading',name='Overview',exact=True).wait_for()
                # Confirm role-based access control: regular members must not see the owner-only Members tab.
                assert member.get_by_role('button',name='Members',exact=True).count()==0
                # Authenticate as a device session for the engineer to simulate the IDE companion plugin.
                dev=api('/api/login',{'email':'engineer@example.com','password':'engineer-password-123','kind':'device','label':'Browser smoke laptop'})['token']
                # Extract privacy-preserving metadata features for a verbose prompt and its shorter proposal.
                meta,_=features('Can you please explain binary search in Python','test-session','mai-code-2-flash',proposal='explain binary search in Python')
                # Tag the metadata payload with the Copilot platform identifier.
                meta['platform']='copilot'
                # Send the metadata to /api/analyse to detect optimisation opportunities.
                r=api('/api/analyse',meta,dev)
                # Verify that prompt_compression was flagged as a finding.
                assert any(f['kind']=='prompt_compression' for f in r['findings'])
                # Grab the ID of the prompt_compression finding so we can record a user decision.
                fid=next(f['id'] for f in r['findings'] if f['kind']=='prompt_compression')
                # Report back to /api/decision that the user accepted the compression suggestion manually.
                api('/api/decision',{'ids':[fid],'decision':'accepted_manual'},dev)
                # Small helper to format OpenTelemetry key-value attributes using intValue or stringValue.
                def attr(k,v):
                    return {'key':k,'value':{'intValue' if isinstance(v,int) else 'stringValue':v}}
                # Build an OTLP JSON trace batch simulating a Copilot Chat model call with token counts.
                batch={'resourceSpans':[{'resource':{'attributes':[attr('service.name','copilot-chat')]},'scopeSpans':[{'spans':[{'name':'chat mai-code-2-flash','traceId':'aa'*16,'spanId':'bb'*8,'startTimeUnixNano':str(time.time_ns()),'attributes':[attr('gen_ai.response.model','mai-code-2-flash'),attr('input_tokens',1000),attr('output_tokens',200)]}]}]}]}
                # Ingest the synthetic OTel trace batch into our backend telemetry endpoint.
                api('/otel/v1/traces',batch,dev)
                # Switch the owner's browser tab to the Receipts page to verify live ingestion appears in the table.
                page.get_by_role('button',name='Receipts').click()
                # Wait up to 10s for the Engineer's receipt row to appear in the UI.
                page.get_by_role('cell',name='Engineer',exact=True).wait_for(timeout=10000)
                # Confirm the formatted input token count (1,000) is displayed in the receipts table.
                page.get_by_role('cell',name='1,000',exact=True).wait_for()
                # Switch to the Optimisation page to inspect recorded prompt-optimisation findings.
                page.get_by_role('button',name='Optimisation',exact=True).click()
                # Confirm the prompt compression category heading is shown.
                page.get_by_role('heading',name='prompt compression',exact=True).wait_for()
                # Confirm the engineer's accepted manual decision is reflected in the UI.
                page.get_by_text('accepted manual',exact=True).first.wait_for()
                # Switch to the Organisation page to verify department and team rollups.
                page.get_by_role('button',name='Organisation',exact=True).click()
                # Confirm the Engineering department rollup row is visible.
                page.get_by_role('cell',name='Engineering',exact=True).wait_for()
                # Confirm the Platform team rollup row is visible.
                page.get_by_role('cell',name='Platform',exact=True).wait_for()
                # Assert that zero uncaught JavaScript errors occurred during the entire browser session.
                assert not errors,errors
                # Log final success before shutting down Chromium.
                print('Browser: live ingestion, receipts, comparison, team aggregation and member permissions PASS')
                # Cleanly close the Playwright browser instance.
                browser.close()
        # Always terminate and reap the Uvicorn subprocess even if an assertion failed.
        finally:
            p.terminate()
            p.wait(timeout=5)
# Run main() only when executed directly as a standalone smoke-test script.
if __name__=='__main__':
    main()
