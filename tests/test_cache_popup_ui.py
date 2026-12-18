"""Optional real Tkinter UI smoke test; requires a graphical display."""
import sys, unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
import hook

class PopupTests(unittest.TestCase):
    def test_cache_buttons(self):
        orig=tk.Tk
        try:
            probe=orig();probe.destroy()
        except tk.TclError:
            self.skipTest('No graphical display')
        answer='Full saved answer.\n' + 'Complete content.\n'*100 + 'END OF ANSWER'
        for label, status in [('Accept & reuse','accepted_block_requested'),('Reject','rejected'),('X','rejected')]:
            errors=[]; clicked=[]
            def root_factory(*args,**kwargs):
                root=orig(*args,**kwargs)
                def walk(w):
                    yield w
                    for child in w.winfo_children():yield from walk(child)
                def click():
                    try:
                        text=next(w for w in walk(root) if isinstance(w,tk.Text))
                        self.assertEqual(text.get('1.0','end-1c'),answer)
                        if label=='X': root.tk.call(root.protocol('WM_DELETE_WINDOW'))
                        else:
                            button=next(w for w in walk(root) if isinstance(w,tk.Button) and w.cget('text')==label)
                            if label == 'Accept & reuse':
                                with patch.object(root, 'destroy', lambda: None):
                                    button.invoke()
                                self.assertEqual(root.clipboard_get(), answer)
                                root.destroy()
                            else:
                                button.invoke()
                        clicked.append(True)
                    except Exception as exc:
                        errors.append(str(exc));root.destroy()
                root.after(80,click); return root
            with patch.object(tk,'Tk',side_effect=root_factory):
                out=hook.popup([{'kind':'exact_response_cache','reason':'Cached response available'}],answer=answer,legacy=True)
            self.assertFalse(errors);self.assertTrue(clicked);self.assertEqual(out['status'],status)

if __name__=='__main__':unittest.main()
