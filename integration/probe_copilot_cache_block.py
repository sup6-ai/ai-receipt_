# ==============================================================================
# File: integration/probe_copilot_cache_block.py
# Purpose in our project:
#   A minimal, disposable diagnostic probe used to empirically test whether
#   VS Code GitHub Copilot's `userPromptSubmitted` hook honors prompt
#   cancellation responses (`decision`, `legacy`, or `exit2`) in a test folder.
# Responsibilities:
#   - Install a temporary `.github/hooks/ai-receipt-block-probe.json` hook in a
#     disposable workspace (`install` subcommand).
#   - Read the stdin JSON hook payload when Copilot fires (`run` subcommand),
#     ignore any prompt other than the exact harmless test sentence, record a
#     timestamped marker (never prompt text) to `probe-result.jsonl`, and emit
#     the selected cancellation signal.
# ==============================================================================
"""Disposable native Copilot hook capability test; no real prompt content is logged."""
# Standard library CLI argument parser for `install` and `run` subcommands.
import argparse
# Standard library datetime module for recording UTC execution timestamps in the marker log.
import datetime
# Standard library JSON module for reading stdin payloads and formatting hook config/responses.
import json
# Path for resolving workspace, hook config, and marker file paths cleanly.
from pathlib import Path
# Standard library sys module for reading stdin, writing stderr, locating Python, and exiting with code 2.
import sys
# Standard library shlex module for POSIX shell-quoting the bash hook command.
import shlex


# Execute the hook probe for a given cancellation protocol (`decision`, `legacy`, or `exit2`).
def run(mode):
    # Read the JSON hook payload sent by VS Code Copilot over standard input.
    payload = json.load(sys.stdin)
    # If the stdin payload is not a JSON object, return an empty hook response and exit 0.
    if not isinstance(payload, dict):
        # Output empty JSON and exit cleanly so real Copilot usage is unaffected.
        print('{}'); return 0
    # This test is intentionally limited to the exact harmless test prompt.
    # Ignore every prompt except the hardcoded test string so real developer prompts are never logged or blocked.
    if payload.get('prompt') != 'AI Receipt cancellation capability test':
        # Output empty JSON and exit cleanly without touching the marker file.
        print('{}'); return 0
    # Store the execution marker file next to this script so the user can verify the hook ran.
    path = Path(__file__).resolve().with_name('probe-result.jsonl')
    # Open the marker log in append mode and write only the mode and UTC ISO timestamp (zero prompt content).
    with path.open('a', encoding='utf-8') as f:
        # Append a single JSONL record proving the hook was invoked for this test mode.
        f.write(json.dumps({'mode': mode, 'time': datetime.datetime.now(datetime.timezone.utc).isoformat()})+'\n')
    # Fixed user-facing stop message returned to Copilot when testing prompt cancellation.
    reason = 'AI Receipt test: prompt cancellation requested before model execution.'
    # Mode 'decision': emit the structured decision='block' JSON response on stdout.
    if mode == 'decision':
        # Print the block decision object for Copilot hook hosts supporting modern decision schemas.
        print(json.dumps({'decision': 'block', 'reason': reason}))
    # Mode 'legacy': emit the older continue=False / stopReason JSON schema on stdout.
    elif mode == 'legacy':
        # Print the legacy stop payload for Copilot hook hosts expecting continue=False.
        print(json.dumps({'continue': False, 'stopReason': reason}))
    # Mode 'exit2': write the reason to stderr and exit with code 2 (Unix-style blocking hook convention).
    else:
        # Send the cancellation reason to standard error as expected by exit-code-2 hook protocols.
        print(reason, file=sys.stderr)
        # Return exit status 2 to signal a hard block to the hook runner.
        return 2
    # Return exit status 0 when JSON stdout cancellation was emitted.
    return 0


# Generate and write the disposable Copilot hook configuration inside `<workspace>/.github/hooks/`.
def install(workspace, mode):
    # Resolve the target workspace path and create it if it does not yet exist.
    root = Path(workspace).resolve()
    # Ensure the disposable workspace directory exists before creating `.github/hooks`.
    root.mkdir(parents=True, exist_ok=True)
    # Build the standard VS Code Copilot workspace hooks directory path.
    hookdir = root / '.github' / 'hooks'
    # Create `.github/hooks` recursively if missing.
    hookdir.mkdir(parents=True, exist_ok=True)
    # Use a probe-specific JSON filename so existing project hook files are left intact.
    path = hookdir / 'ai-receipt-block-probe.json'
    # Resolve the absolute path to this script so Copilot invokes it regardless of cwd.
    script = Path(__file__).resolve()
    # Build the argv list that invokes `python probe_copilot_cache_block.py run <mode>`.
    argv = [sys.executable, str(script), 'run', mode]
    # Helper to single-quote each argument safely for PowerShell `& '...'` invocation.
    def ps(s): return "'" + s.replace("'", "''") + "'"
    # Build the Copilot hook manifest registering `userPromptSubmitted` for both PowerShell and bash shells.
    cfg = {'version': 1, 'hooks': {'userPromptSubmitted': [{'type': 'command', 'powershell': '& ' + ' '.join(map(ps,argv)), 'bash': shlex.join(argv), 'timeoutSec': 30}]}}
    # Guard against silently overwriting a probe file configured for a different cancellation mode.
    if path.exists():
        # Parse the existing hook manifest to compare against the requested configuration.
        existing = json.loads(path.read_text(encoding='utf-8'))
        # Refuse to proceed if an earlier probe config differs so the tester removes it intentionally first.
        if existing != cfg:
            # Abort with a clear instruction pointing to the existing probe file.
            raise SystemExit('Remove the previous probe configuration before changing mode: '+str(path))
    # Write the hook manifest JSON formatted with 2-space indentation.
    path.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
    # Print step-by-step manual verification instructions for running the probe in VS Code.
    print('Installed test hook:', path)
    # Remind the tester to trust the disposable workspace and use cloud Copilot (not Local).
    print('Open this disposable folder in VS Code, trust it, select Copilot (not Local), and submit exactly:')
    # Print the exact harmless trigger prompt expected by `run()`.
    print('AI Receipt cancellation capability test')
    # Show where the timestamped invocation marker file will be written.
    print('Hook execution marker:', script.with_name('probe-result.jsonl'))
    # Clarify that the marker proves hook execution only, and remind the tester to clean up afterwards.
    print('Remove the test hook after the experiment. A marker proves invocation only, not cancellation.')


# CLI entry point dispatching between `install` (setup) and `run` (Copilot hook execution).
if __name__ == '__main__':
    # Create the top-level argument parser.
    parser = argparse.ArgumentParser()
    # Require either the `install` or `run` subcommand.
    sub = parser.add_subparsers(dest='action', required=True)
    # Register `install <workspace> [--mode decision|legacy|exit2]` defaulting to `decision`.
    p = sub.add_parser('install'); p.add_argument('workspace'); p.add_argument('--mode', choices=['decision','legacy','exit2'], default='decision')
    # Register `run <decision|legacy|exit2>` used inside the generated hook command.
    p = sub.add_parser('run'); p.add_argument('mode', choices=['decision','legacy','exit2'])
    # Parse CLI arguments from sys.argv.
    a = parser.parse_args()
    # Execute `install()` when invoked by the developer, or `run()` when invoked by the Copilot hook host.
    if a.action == 'install': install(a.workspace, a.mode)
    # Propagate `run()`'s exit code (such as 2 in `exit2` mode) to the caller process.
    else: sys.exit(run(a.mode))
