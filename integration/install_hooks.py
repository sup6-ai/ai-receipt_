# ==============================================================================
# File: integration/install_hooks.py
# What this file does in our project:
#   Installs and safely updates the workspace-level `.github/hooks/ai-receipt.json`
#   hook configuration file so GitHub Copilot / VS Code can invoke AI Receipt
#   during prompt, tool, stop, and compaction lifecycle events.
# What it is responsible for:
#   1. Validating the chosen workspace folder and resolving the hook target path.
#   2. Building either legacy or modern hook event definitions (and optional
#      prompt-transform events) with cross-platform PowerShell and Bash commands.
#   3. Backing up differing hook files (only with explicit replace permission)
#      and writing the new JSON file atomically via a temporary file.
#   4. Adding the hook file patterns to `.git/info/exclude` so the local hook
#      installation does not pollute the repository's `git status`.
# ==============================================================================

"""Install dedicated workspace hooks, with explicit user consent."""
# Import standard libraries: `argparse` for CLI flags, `json` for reading/writing hook config,
# `sys` (standard runtime module), `shlex` for safe POSIX shell quoting, `os` for atomic file
# descriptors/replace, `secrets` for random backup suffixes, and `tempfile` for atomic writes.
import argparse,json,sys,shlex,os,secrets,tempfile
# Import `Path` for clean, OS-independent filesystem path manipulation.
from pathlib import Path
# Import `command` to resolve the exact runtime command list needed to invoke `hook.py`
# (either via Python or the frozen `AIReceipt.exe` binary).
from runtime_command import command

# Define `install(...)` to write or update `.github/hooks/ai-receipt.json` inside `workspace`;
# we need this to wire Copilot workspace events into `hook.py` safely without clobbering user edits.
def install(workspace,legacy=False,transform=False,explicit_mode=False,replace=False):
    # Resolve the user-provided workspace directory to an absolute, canonical path.
    root=Path(workspace).resolve()
    # Abort early if the path is not an existing directory so we do not create stray folders.
    if not root.is_dir():
        # Raise a user-friendly error message asking for a valid workspace folder.
        raise ValueError('Choose an existing workspace folder')
    # Target the dedicated AI Receipt hook file inside `.github/hooks/`.
    path=root/'.github'/'hooks'/'ai-receipt.json'
    # Ensure `.github/hooks` exists before attempting to write or inspect the hook file.
    path.parent.mkdir(parents=True,exist_ok=True)
    # Build the base command vector that runs `hook.py` in the current installation mode.
    args=command('hook.py')
    # Define helper `ps(s)` to single-quote arguments safely for PowerShell (doubling single quotes).
    def ps(s):
        # Wrap `s` in single quotes with any embedded `'` escaped as `''`.
        return "'"+str(s).replace("'","''")+"'"
    # Map lifecycle event names to `hook.py` kind names, selecting either legacy or modern event schemas.
    events={'UserPromptSubmit':'prompt','PreToolUse':'tool_pre','PostToolUse':'tool_post','Stop':'stop','PreCompact':'precompact'} if legacy else {'userPromptSubmitted':'prompt','preToolUse':'tool_pre','postToolUse':'tool_post','postToolUseFailure':'tool_failure','agentStop':'stop','preCompact':'precompact'}
    # When prompt transformation is enabled in modern mode, route prompt submission through
    # `reuse_prompt` and subscribe to the `userPromptTransformed` event.
    if transform and not legacy:
        # Handle initial prompt submission with cache/reuse logic before transformation.
        events['userPromptSubmitted']='reuse_prompt'
        # Handle the transformed prompt event separately after Copilot applies edits.
        events['userPromptTransformed']='transform'
    # Optionally append an explicit `legacy` or `modern` CLI argument when invoked from standalone CLI mode.
    mode_arg=(' legacy' if legacy else ' modern') if explicit_mode else ''
    # Construct the complete hook JSON structure with PowerShell, Bash, and mode-specific timeout fields.
    config={'version':1,'hooks':{event:[{'type':'command','powershell':'& '+' '.join(map(ps,args))+f' {kind}{mode_arg}','bash':shlex.join(args)+f' {kind}{mode_arg}',**({'timeout':60} if legacy else {'timeoutSec':60})}] for event,kind in events.items()}}
    # Check if an existing `ai-receipt.json` file is already present before writing.
    if path.exists():
        # Read and parse the existing hook file (using `utf-8-sig` to tolerate any UTF-8 BOM).
        old=json.loads(path.read_text(encoding='utf-8-sig'))
        # Preserve an existing `disableAllHooks: true` flag so we respect user opt-outs.
        if old.get('disableAllHooks') is True:
            # Copy the opt-out flag into the newly generated configuration.
            config['disableAllHooks'] = True
        # If the existing file already matches the target config identically, skip rewriting.
        if old==config:
            # Return the existing path without touching timestamps or creating unnecessary backups.
            return path
        # Refuse to overwrite differing hook files unless `replace=True` was explicitly authorized.
        if not replace:
            # Prompt the caller/user to review the existing hook or re-run with `--replace`.
            raise ValueError(f'Existing hook differs: {path}. Review it or use --replace to back it up and replace it.')
        # Generate a unique backup filename in the same folder using a 12-hex-char random token.
        backup=path.with_name('ai-receipt.json.backup-'+secrets.token_hex(6))
        # Save the raw bytes of the previous hook file to the backup path before replacing it.
        backup.write_bytes(path.read_bytes())
    # Create a temporary file in `.github/hooks` so `os.replace` can swap it atomically on the same filesystem.
    fd,tmp=tempfile.mkstemp(prefix='ai-receipt-',suffix='.tmp',dir=path.parent)
    # Write the JSON config to the temp file and guarantee cleanup of any leftover temp file on error.
    try:
        # Open the raw file descriptor as UTF-8 text and write pretty-printed JSON.
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            # Serialize `config` with 2-space indentation for readability.
            json.dump(config,f,indent=2)
        # Atomically replace the target hook file with the fully written temp file.
        os.replace(tmp,path)
    # Clean up the temporary file if an exception occurred before `os.replace` succeeded.
    finally:
        # Remove the leftover temp file only if it still exists on disk.
        if os.path.exists(tmp):
            # Delete the orphaned temporary file.
            os.unlink(tmp)
    # Locate the local Git exclude file (which ignores files locally without editing `.gitignore`).
    exclude=root/'.git'/'info'/'exclude'
    # Only update excludes when the workspace is a Git repo with an existing `.git/info/exclude`.
    if exclude.exists():
        # Read the current contents of `.git/info/exclude`.
        data=exclude.read_text(encoding='utf-8')
        # Define the exact relative patterns for our hook file and any backup files we create.
        patterns=['/.github/hooks/ai-receipt.json','/.github/hooks/ai-receipt.json.backup-*']
        # Find which of our patterns are not yet listed on their own line in `exclude`.
        missing=[p for p in patterns if p not in data.splitlines()]
        # Append any missing exclude patterns so the user's Git working tree stays clean.
        if missing:
            # Write the original exclude text followed by the newly added pattern lines.
            exclude.write_text(data+'\n'+'\n'.join(missing)+'\n',encoding='utf-8')
    # Return the path to the installed hook configuration file.
    return path

# Provide a command-line entry point so `install_hooks.py` can also be invoked manually.
if __name__=='__main__':
    # Create the argument parser for CLI invocation.
    p=argparse.ArgumentParser()
    # Require the target workspace directory path as a positional argument.
    p.add_argument('workspace')
    # Add `--legacy` flag to generate legacy VS Code/Copilot hook event names.
    p.add_argument('--legacy',action='store_true')
    # Add `--transform` flag to enable prompt-reuse and transform hook bindings.
    p.add_argument('--transform',action='store_true')
    # Add `--replace` flag to allow backing up and replacing a differing existing hook file.
    p.add_argument('--replace',action='store_true')
    # Parse the command-line flags provided by the user.
    a=p.parse_args()
    # Run the installer with `explicit_mode=True` and print the installed hook file path.
    print('Installed:',install(a.workspace,a.legacy,a.transform,explicit_mode=True,replace=a.replace))
