"""Commands for source and frozen runtime; hooks must retain stdin/stdout."""
import sys
from pathlib import Path


def command(script, *args):
    if script not in ('hook.py','native_advice.py','portable_worker.py','desktop_setup.py'):
        raise ValueError('Unsupported runtime entry')
    if getattr(sys,'frozen',False):
        return [sys.executable,'--runtime',script,*args]
    exe=Path(sys.executable)
    if sys.platform=='win32' and exe.name.lower()=='pythonw.exe':
        exe=exe.with_name('python.exe')
    return [str(exe),str(Path(__file__).resolve().with_name(script)),*args]
