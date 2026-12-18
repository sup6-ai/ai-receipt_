# ==============================================================================
# File: integration/repair_workspace.py
# What this file does in our project:
#   Provides a CLI utility and helper function to safely upgrade or repair an
#   existing `.github/hooks/ai-receipt.json` workspace hook file without
#   disturbing unrelated user hooks.
# What it is responsible for:
#   1. Verifying that the target workspace path is a real directory.
#   2. Detecting whether the existing hook file uses legacy, transform, or
#      observe mode when no explicit `--mode` override is supplied.
#   3. Delegating to `install_hooks.install` with `replace=True` to rewrite and
#      back up the AI Receipt hook configuration cleanly.
# ==============================================================================

"""One-time upgrade of an existing dedicated AI Receipt workspace hook file."""
# Standard-library modules: argparse handles CLI arguments and json parses the existing hook file.
import argparse, json
# Path provides cross-platform filesystem path resolution and directory checks.
from pathlib import Path
# Import the hook installation routine that performs the safe backup and rewrite.
from install_hooks import install


# Upgrades or repairs the AI Receipt hook configuration in the specified developer workspace.
def repair(workspace, mode=None):
    # Resolve the workspace path to an absolute canonical Path.
    workspace=Path(workspace).resolve()
    # Ensure the provided path is an existing directory before looking for hook files.
    if not workspace.is_dir():
        # Reject invalid or non-directory paths with a descriptive error.
        raise ValueError('Choose the actual developer workspace folder')
    # Build the expected path to the workspace's AI Receipt hook JSON file.
    path=workspace/'.github'/'hooks'/'ai-receipt.json'
    # Auto-detect the hook mode from the existing file if the caller did not specify one.
    if mode is None:
        # Default to 'transform' mode if the hook file does not yet exist at this path.
        if not path.exists():
            # Select 'transform' as the fallback mode before proceeding.
            mode = 'transform'
        # Otherwise, inspect the existing hook file to preserve its current integration style.
        else:
            # Read and parse the existing JSON file (handling optional UTF-8 BOM via utf-8-sig).
            existing = json.loads(
                path.read_text(encoding='utf-8-sig')
            )
            # Extract the 'hooks' mapping from the parsed configuration (defaulting to an empty dict).
            events = existing.get('hooks') or {}

            # Detect legacy hook format via UserPromptSubmit or Stop event keys.
            if 'UserPromptSubmit' in events or 'Stop' in events:
                # Set mode to 'legacy' to match the existing hook structure.
                mode = 'legacy'
            # Detect transform hook format via the userPromptTransformed event key.
            elif 'userPromptTransformed' in events:
                # Set mode to 'transform' to preserve prompt-transformation hooks.
                mode = 'transform'
            # Fall back to 'observe' mode when neither legacy nor transform keys are present.
            else:
                mode = 'observe'# First-time installation is still performed by the extension.
        # Re-read and parse the hook file to confirm the registered hook events.
        existing=json.loads(path.read_text(encoding='utf-8-sig'))
        # Retrieve the hooks dictionary from the parsed configuration.
        events=existing.get('hooks') or {}
        # Check for legacy event names in the hook dictionary.
        if 'UserPromptSubmit' in events or 'Stop' in events:
            # Assign 'legacy' mode.
            mode='legacy'
        # Otherwise check for the prompt-transform event name.
        elif 'userPromptTransformed' in events:
            # Assign 'transform' mode.
            mode='transform'
        # Otherwise default to read-only observation mode.
        else:
            # Assign 'observe' mode.
            mode='observe'
    # Invoke install() with the resolved mode flags, explicit_mode=True, and replace=True to update the hook file.
    return install(workspace, legacy=mode=='legacy', transform=mode=='transform', explicit_mode=True, replace=True)

# CLI entry point when running this script directly from the terminal.
if __name__=='__main__':
    # Create an argument parser using the module docstring as the help description.
    parser=argparse.ArgumentParser(description=__doc__)
    # Accept an optional positional workspace directory (defaulting to current directory '.').
    parser.add_argument('workspace',nargs='?',default='.')
    # Accept an optional --mode flag to override automatic mode detection when needed.
    parser.add_argument('--mode',choices=['legacy','transform','observe'],help='Override only if this is the actual harness already used in VS Code.')
    # Parse the command-line arguments.
    args=parser.parse_args()
    # Run the repair logic and receive the updated hook file path (or None/falsy if none existed).
    path=repair(args.workspace,args.mode)
    # Report the outcome to the user based on whether a hook file was written.
    if path:
        # Print the path of the updated hook configuration file.
        print('Updated AI Receipt hooks:',path)
        # Reassure the developer that backups were created and unrelated hooks remain intact.
        print('Existing hook configuration backed up if it changed. Other hooks untouched.')
    # Handle the case where no existing AI Receipt hook was upgraded.
    else:
        # Direct the user to the standard extension/dashboard onboarding flow for new workspaces.
        print('No existing AI Receipt workspace hook. For a new workspace, use the existing dashboard/extension connection flow.')
