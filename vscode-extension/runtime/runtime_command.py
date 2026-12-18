# ==============================================================================
# File: integration/runtime_command.py
# What this file does in our project:
#   Builds the subprocess argument list needed to launch internal helper
#   scripts consistently whether AI Receipt is running from Python source or
#   as a PyInstaller-frozen standalone executable.
# What it is responsible for:
#   1. Enforcing an allowlist of supported internal runtime entry scripts.
#   2. Routing frozen builds through `--runtime <script>` on the bundled binary.
#   3. Replacing `pythonw.exe` with `python.exe` on Windows in source mode so
#      hook subprocesses retain working stdin/stdout pipes.
# ==============================================================================

"""Commands for source and frozen runtime; hooks must retain stdin/stdout."""
# sys tells us whether we are frozen, which interpreter launched us, and the OS platform.
import sys
# Path lets us safely inspect executable names and resolve sibling script paths.
from pathlib import Path


# Constructs an argv list to invoke one of the allowlisted runtime entry scripts with optional args.
def command(script, *args):
    # Reject any script name outside our fixed allowlist to prevent arbitrary script execution.
    if script not in ('hook.py','native_advice.py','portable_worker.py','desktop_setup.py'):
        # Fail fast with ValueError when an unrecognized entry script is requested.
        raise ValueError('Unsupported runtime entry')
    # When packaged as a frozen executable, dispatch back into the same binary with --runtime.
    if getattr(sys,'frozen',False):
        # Return the frozen executable command list forwarding the target script name and args.
        return [sys.executable,'--runtime',script,*args]
    # In source mode, wrap the current Python interpreter path in a Path object for inspection.
    exe=Path(sys.executable)
    # On Windows, pythonw.exe has no console/stdio; switch to python.exe so hooks keep stdin/stdout.
    if sys.platform=='win32' and exe.name.lower()=='pythonw.exe':
        # Point to python.exe in the same directory as pythonw.exe.
        exe=exe.with_name('python.exe')
    # Return the interpreter path, the absolute sibling path to `script`, and all forwarded arguments.
    return [str(exe),str(Path(__file__).resolve().with_name(script)),*args]
