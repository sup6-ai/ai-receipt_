# ==============================================================================
# File: tests/test_cache_popup_ui.py
# What this file does in our project:
#   Optional real-GUI smoke test for the Tkinter cached-answer popup dialog in
#   integration/hook.py.
# What it is responsible for:
#   1. Probing whether a graphical display (Tk) is available and skipping cleanly
#      in headless CI environments.
#   2. Rendering a multi-line cached answer inside the real Tkinter Text widget
#      and verifying its full content is displayed intact.
#   3. Simulating user clicks on "Accept & reuse", "Reject", and the window close
#      ("X") button to confirm hook.popup() returns the expected decision statuses.
# ==============================================================================
"""Optional real Tkinter UI smoke test; requires a graphical display."""
# Import sys for module search path setup and unittest for the test runner/assertions.
import sys, unittest
# Import Path to locate the integration/ directory relative to this test file.
from pathlib import Path
# Import patch to intercept tk.Tk instantiation so we can inject automated button clicks.
from unittest.mock import patch
# Import Tkinter (the standard Python GUI toolkit) used by hook.popup().
import tkinter as tk
# Add integration/ to sys.path so we can import the hook module directly.
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
# Import hook, which defines the desktop popup UI for cache reuse and prompt optimisation.
import hook

# Test case that drives real Tkinter widgets inside hook.popup().
class PopupTests(unittest.TestCase):
    # Verify that the Text widget displays the full cached answer and each button/close action returns the right status.
    def test_cache_buttons(self):
        # Save a reference to the real tk.Tk class before patching it inside the test loop.
        orig=tk.Tk
        # Probe whether a display server is available; if not (e.g. headless Linux CI), skip the test gracefully.
        try:
            # Create and immediately destroy a temporary root window to test GUI availability.
            probe=orig()
            probe.destroy()
        # TclError indicates no display / window manager is available.
        except tk.TclError:
            self.skipTest('No graphical display')
        # Construct a long multi-line cached answer to verify the scrollable Text widget preserves every line.
        answer='Full saved answer.\n' + 'Complete content.\n'*100 + 'END OF ANSWER'
        # Exercise each popup exit path: Accept & reuse button, Reject button, and window close ('X').
        for label, status in [('Accept & reuse','accepted_block_requested'),('Reject','rejected'),('X','rejected')]:
            # Track any assertion or widget lookup errors and confirm the scheduled click callback actually ran.
            errors=[]
            clicked=[]
            # Custom tk.Tk factory that schedules an automated UI check/click 80 ms after the popup opens.
            def root_factory(*args,**kwargs):
                # Instantiate the real Tkinter root window using the saved original class.
                root=orig(*args,**kwargs)
                # Depth-first generator yielding the root and every descendant widget in the window tree.
                def walk(w):
                    yield w
                    for child in w.winfo_children():
                        yield from walk(child)
                # Scheduled callback executed on the Tk event loop once widgets have been laid out.
                def click():
                    # Catch any assertion/lookup failure so the Tk mainloop doesn't hang forever.
                    try:
                        # Locate the tk.Text widget displaying the cached answer.
                        text=next(w for w in walk(root) if isinstance(w,tk.Text))
                        # Assert the Text widget contains the entire unmodified cached answer string.
                        self.assertEqual(text.get('1.0','end-1c'),answer)
                        # If testing the window 'X' close button, invoke the WM_DELETE_WINDOW protocol handler.
                        if label=='X':
                            root.tk.call(root.protocol('WM_DELETE_WINDOW'))
                        # Otherwise find the matching tk.Button by its label text and invoke its click command.
                        else:
                            button=next(w for w in walk(root) if isinstance(w,tk.Button) and w.cget('text')==label)
                            button.invoke()
                        # Mark that the simulated user action completed without error.
                        clicked.append(True)
                    # Record the exception message and force-destroy the window so the test terminates cleanly.
                    except Exception as exc:
                        errors.append(str(exc))
                        root.destroy()
                # Schedule click() after 80 ms so hook.popup() has finished building widgets and entered mainloop().
                root.after(80,click)
                return root
            # Patch tk.Tk with our instrumented factory while calling hook.popup() in legacy mode.
            with patch.object(tk,'Tk',side_effect=root_factory):
                out=hook.popup([{'kind':'exact_response_cache','reason':'Cached response available'}],answer=answer,legacy=True)
            # Confirm no callback errors occurred, the click handler ran, and the returned status matches expectations.
            self.assertFalse(errors)
            self.assertTrue(clicked)
            self.assertEqual(out['status'],status)

# Standard unittest entry point when executed directly.
if __name__=='__main__':
    unittest.main()
