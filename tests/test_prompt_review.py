import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integration'))
import desktop_config
from native_advice import run
from portable_platforms import configure_advice, restore


class ReviewTests(unittest.TestCase):
    def test_per_client_selection_and_disconnect(self):
        cfg = {'user': {'id': 'test'}}
        with tempfile.TemporaryDirectory() as directory, (
            patch.object(desktop_config, 'request', return_value={'id':'test', 'session_kind':'device'})
        ), patch.object(desktop_config, 'save'), patch.object(desktop_config, 'start_helper'), patch.object(
            desktop_config, 'startup_path', return_value=None
        ), patch.object(desktop_config, 'review_path', return_value=Path(directory)/'hooks.json') as path:
            desktop_config.configure(cfg, ['codex', 'copilot'], '', 'observe', False,
                                     False, False, ['codex', 'cursor'], False)
            path.assert_called_once_with('codex')
            self.assertEqual(cfg['portable_advice'], ['codex'])
            self.assertEqual(cfg['portable_readers'], ['codex', 'copilot'])
            self.assertEqual(desktop_config.rollback(cfg), [])
            self.assertFalse(path.return_value.exists())

    def test_preserve_existing_hooks_and_restore(self):
        for client, event in [('codex', 'UserPromptSubmit'), ('cursor', 'beforeSubmitPrompt'),
                              ('copilot', 'userPromptSubmitted')]:
            with self.subTest(client=client), tempfile.TemporaryDirectory() as directory:
                path = Path(directory)/'hooks.json'
                original = json.dumps({'hooks': {event: [{'other': True}]}})
                path.write_text(original)
                record = configure_advice(path, client)
                self.assertIsNone(configure_advice(path, client))
                first, entry = json.loads(path.read_text())['hooks'][event]
                self.assertEqual(first, {'other': True})
                if client in ('codex', 'claude'):
                    entry = entry['hooks'][0]
                self.assertIn(client, str(entry))
                self.assertTrue(restore(record))
                self.assertEqual(path.read_text(), original)

    def test_accept_decline_and_disabled(self):
        result = {'findings': [{'kind':'prompt_compression','id':'1','reason':'Repeated lines'}]}
        prompt = {'prompt': 'example log line repeated many times ' * 20}
        with patch('hook.request', return_value=result), patch(
            'hook.caveman_proposal', return_value=('short', ['caveman'])
        ), patch('hook.popup') as popup:
            for client in ['codex', 'claude', 'gemini', 'cursor', 'copilot']:
                cfg = {'portable_advice':[client], 'portable_active':True}
                popup.return_value = {'kind':'prompt_compression','status':'accepted_block_requested'}
                decision = run(client, prompt, cfg)
                self.assertEqual(decision, {})
                popup.return_value = {'status':'rejected'}
                self.assertEqual(run(client, prompt, cfg), {})
                popup.reset_mock()
                cfg['portable_active'] = False
                self.assertEqual(run(client, prompt, cfg), {})
                popup.assert_not_called()

    def test_codex_reuses_saved_answer_through_shared_hook(self):
        cfg = dict(portable_active=True, portable_advice=['codex'], cache_enabled=True)
        with patch('hook.shared_cache.private_lookup', return_value='saved') as lookup, patch(
            'hook.caveman_proposal', return_value=('hi', [])
        ), patch('hook.popup', return_value={'kind':'exact_response_cache','status':'accepted_local_reuse'}) as popup, patch('hook.request') as api:
            result = run('codex', {'prompt':'hi'}, cfg)
            self.assertEqual(result['decision'], 'block')
            self.assertEqual(popup.call_args.args[3], 'saved')
            self.assertTrue(lookup.call_args.kwargs['accept'])
            api.assert_not_called()

