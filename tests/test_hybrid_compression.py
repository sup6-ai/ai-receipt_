# ==============================================================================
# File: tests/test_hybrid_compression.py
# Purpose: Contract and safety unit tests for hybrid prompt compression ("Caveman"),
#          covering lossless validation, fenced blocks, JSON preservation, consent,
#          secret filtering, resource limits, and hook prompt-rewrite popups.
# Responsibility: Verify that CavemanCompressor, caveman_proposal, features, and
#                 hook.main behave safely under mocked subprocess CLI and HTTP
#                 responses without needing the real external binary installed.
# ==============================================================================

"""Caveman contract tests with controlled CLI results, not a real binary benchmark."""
# Import standard library modules for JSON parsing, module path adjustment, temp dirs, unit tests, and subprocess exceptions.
import json, sys, tempfile, unittest, subprocess
# Import Path to compute the repository root and inspect temporary working directories used by subprocess calls.
from pathlib import Path
# Import patch and Mock to simulate external CLI subprocess runs, network requests, and UI popups deterministically.
from unittest.mock import patch, Mock
# Resolve the project root directory and prepend integration/ and backend/ to sys.path so test imports resolve cleanly.
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'integration'),str(ROOT/'backend')]
# Import the CavemanCompressor orchestrator and the repetition-preservation verifier under test.
from hybrid_compression import CavemanCompressor, repetitions_preserved
# Import the client-side proposal helper that checks consent and secrets before calling the backend.
from compression_client import caveman_proposal
# Import the backend feature extraction helper to confirm it does not silently alter prompts.
from features import features
# Import the IDE hook entrypoint to test the end-to-end prompt-transform popup workflow.
import hook

# Define a representative repeated log line used across repetition-compression test cases.
LINE='ERROR database connection refused'
# Build a 40-line repeated log block that should qualify for safe repetition elision.
LOGS=(LINE+'\n')*40
# Define the expected Caveman elision output preserving 1 line and accurately reporting 39 elided duplicates.
SHORT=LINE+'\n… caveman: 39 identical lines elided …\n'

# Helper function that builds a fake subprocess.CompletedProcess-like Mock with stdout and JSON stderr telemetry.
def response(candidate,kind='repetition',**extra):
    # Encode the candidate output on stdout and pack content_type plus token counts (and overrides) as JSON on stderr.
    return Mock(stdout=candidate.encode(),stderr=json.dumps({'content_type':kind,'tokens_before':400,'tokens_after':20,**extra}).encode())

# Test suite grouping all contract and safety tests for the hybrid compression pipeline.
class Tests(unittest.TestCase):
    # Initialize a fresh CavemanCompressor and mock its status check so tests run without the external binary.
    def setUp(self):
        # Create a new CavemanCompressor instance for each test method.
        self.c=CavemanCompressor()
        # Patch status() to report that the Caveman binary is installed, and schedule automatic cleanup after the test.
        self.ready=patch.object(self.c,'status',return_value={'caveman_installed':True});self.ready.start();self.addCleanup(self.ready.stop)
    # Verify that natural language, constraint prompts, and code blocks are never altered or unsafely reduced.
    def test_natural_and_code_unchanged(self):
        # Iterate over sample natural-text prompts and a repeated code snippet paired with their detected types.
        for prompt, kind in [('brooooo please pls help me understand python programming language','text'), ('Please do not delete 23 records.\nKeep all records.','text'), ('print(1)\n'*40,'code')]:
            # Mock subprocess.run to return the prompt unchanged with equal token counts (400 -> 400).
            with patch('hybrid_compression.subprocess.run', return_value=response(prompt,kind,tokens_after=400)) as run:
                # Assert the compressor keeps the original prompt intact in its proposal.
                self.assertEqual(self.c.compress(prompt)['proposal'],prompt)
                # Assert feature extraction also leaves the prompt text unchanged.
                self.assertEqual(features(prompt,'s')[1],prompt)
                # Confirm the CLI was invoked with the standard 'compress' subcommand.
                self.assertEqual(run.call_args.args[0][1:],['compress'])
        # Mock a response that tries to rewrite long prose into 'omitted details' with type 'text'.
        with patch('hybrid_compression.subprocess.run', return_value=response('omitted details','text')):
            # Assert the safety gate rejects lossy prose compression and reports 'no_safe_reduction'.
            self.assertEqual(self.c.compress('original paragraph '*100)['status'],'no_safe_reduction')
    # Verify exact repetition compression runs the expected CLI pipeline in ephemeral directories.
    def test_caveman_repetition(self):
        # Define the sequence of mocked subprocess results: initial compress, typed repetition compress, and detect.
        calls=[response(LOGS,'log',tokens_after=400),response(SHORT),Mock(stdout=b'log\n')]
        # Patch subprocess.run with the ordered side_effect list and record all call arguments.
        with patch('hybrid_compression.subprocess.run',side_effect=calls) as run:
            # Compress the repeated log block and verify both the selected engine and elided proposal match expectations.
            r=self.c.compress(LOGS);self.assertEqual(r['engines'],['caveman']);self.assertEqual(r['proposal'],SHORT)
            # Assert the exact sequence of CLI subcommands executed by the compressor.
            self.assertEqual([c.args[0][1:] for c in run.call_args_list],[['compress'],['compress','--type','repetition'],['detect']])
            # Confirm the raw log payload was passed to the first subprocess via stdin bytes.
            self.assertEqual(run.call_args_list[0].kwargs['input'],LOGS.encode())
            # Ensure every temporary working directory used for subprocess isolation was cleaned up afterward.
            self.assertTrue(all(not Path(c.kwargs['cwd']).exists() for c in run.call_args_list))
    # Verify that inaccurate elision counts, dropped lines, or unreachable references are rejected safely.
    def test_wrong_count_dropped_unique_or_unreachable_reference(self):
        # Test multiple malformed/lossy candidates: wrong count (38), truncated line, ccr:// token, extra line, and inflated count.
        for q in [LINE+'\n… caveman: 38 identical lines elided …\n', 'ERROR', 'ccr://abc', SHORT+'other line\n',LINE+'\n… caveman: 999999 identical lines elided …\n']:
            # Mock subprocess.run with an initial log detection followed by the invalid candidate output.
            with patch('hybrid_compression.subprocess.run',side_effect=[response(LOGS,'log',tokens_after=400),response(q)]):
                # Assert every unsafe candidate is discarded and the original LOGS text is preserved.
                self.assertEqual(self.c.compress(LOGS)['proposal'],LOGS)
        # Directly verify repetitions_preserved returns False when a unique trailing error line was dropped.
        self.assertFalse(repetitions_preserved(LOGS+'ERROR unique detail\n',SHORT))
    # Verify compression works inside mixed prose + logs and inside safe markdown fences, while skipping Python fences.
    def test_mixed_and_fence(self):
        # Define a natural-language question header preceding the repeated logs.
        head='Please explain why this is failing.\n'
        # Define test cases for un-fenced mixed text, ```log fences, and generic ``` fences with expected inner slices.
        cases=[(head+LOGS,head+SHORT,head+LOGS,head+SHORT),(head+'```log\n'+LOGS+'```',head+'```log\n'+SHORT+'```',LOGS,SHORT),(head+'```\n'+LOGS+'```',head+'```\n'+SHORT+'```',LOGS,SHORT)]
        # Run each mixed/fenced scenario with mocked CLI responses for the outer/inner log segments.
        for original, expected, body, compressed in cases:
            # Supply the three expected CLI outputs (compress, repetition compress, detect) for the log portion.
            with patch('hybrid_compression.subprocess.run',side_effect=[response(body,'log',tokens_after=400),response(compressed),Mock(stdout=b'log\n')]):
                # Assert only the repeated log section is elided while the surrounding prose/fences stay intact.
                self.assertEqual(self.c.compress(original)['proposal'],expected)
        # Construct a prompt whose repeated lines sit inside an explicit ```python code fence.
        original=head+'```python\n'+LOGS+'```'
        # Mock the initial compress response and assert the Python-fenced block is not rewritten as a repetition log.
        with patch('hybrid_compression.subprocess.run',return_value=response(LOGS,'log',tokens_after=400)) as run:
            # Assert the proposal equals the original prompt and only the single initial CLI check ran.
            self.assertEqual(self.c.compress(original)['proposal'],original);run.assert_called_once()
    # Verify whitespace minification is accepted for JSON only when exact key-value multiset semantics match.
    def test_json_preservation(self):
        # Define formatted JSON (including duplicate "id" keys) and its exact whitespace-minified equivalent.
        p=' {\n    "id":  42,\n    "title": "a b",\n    "id": 43\n }\n';q='{"id":42,"title":"a b","id":43}'
        # Mock a JSON compression response returning the exact minified string q.
        with patch('hybrid_compression.subprocess.run',return_value=response(q,'json')) as run:
            # Assert the minified JSON is accepted and only the base 'compress' command was needed.
            self.assertEqual(self.c.compress(p)['proposal'],q);self.assertEqual(run.call_args.args[0][1:],['compress'])
        # Test corrupt JSON candidates: dropped duplicate key, stripped space inside string value, and altered integer value.
        for bad in ['{"id":43,"title":"a b"}','{"id":42,"title":"ab","id":43}','{"id":42,"title":"a b","id":44}']:
            # Mock the compressor returning each invalid JSON candidate.
            with patch('hybrid_compression.subprocess.run',return_value=response(bad,'json')):
                # Assert semantic validation rejects the alteration and falls back to original p.
                self.assertEqual(self.c.compress(p)['proposal'],p)
    # Verify graceful fallback when the CLI reports errors, bad JSON, wrong types, timeouts, or missing binary.
    def test_failed_report_and_binary(self):
        # Loop over error metadata, zero token savings, and malformed stderr JSON.
        for report in [response(SHORT,error='store_failed'),response(SHORT,tokens_after=400),Mock(stdout=SHORT.encode(),stderr=b'invalid json')]:
            # Mock subprocess.run to emit each failure mode.
            with patch('hybrid_compression.subprocess.run',return_value=report):
                # Assert the original prompt is returned untouched.
                self.assertEqual(self.c.compress(LOGS)['proposal'],LOGS)
        # Mock a repetition candidate mislabeled as 'text' instead of 'repetition'.
        with patch('hybrid_compression.subprocess.run',side_effect=[response(LOGS,'log',tokens_after=400),response(SHORT,'text')]):
            # Assert the type mismatch prevents unsafe acceptance and preserves LOGS.
            self.assertEqual(self.c.compress(LOGS)['proposal'],LOGS)
        # Mock subprocess.run raising TimeoutExpired after 5 seconds.
        with patch('hybrid_compression.subprocess.run',side_effect=subprocess.TimeoutExpired('engine',5)):
            # Assert the returned status explicitly reports 'timeout'.
            self.assertEqual(self.c.compress(LOGS)['status'],'timeout')
        # Mock status() reporting that the Caveman CLI is not installed.
        with patch.object(self.c,'status',return_value={'caveman_installed':False}):
            # Assert the returned status explicitly reports 'unavailable'.
            self.assertEqual(self.c.compress(LOGS)['status'],'unavailable')
    # Verify client-side consent checks, secret redaction guardrails, network timeouts, and feature extraction.
    def test_consent_secrets_and_unavailable(self):
        # Patch the HTTP request helper used by compression_client.
        with patch('compression_client.request') as req:
            # Without compression_consent=True, caveman_proposal must return the original prompt and no engines.
            self.assertEqual(caveman_proposal(LOGS,{}),(LOGS,[]))
            # Build a prompt containing a password secret; confirm it is not sent over the network and remains unchanged.
            sensitive='password: supersecret123\n'+LOGS;self.assertEqual(caveman_proposal(sensitive,{'compression_consent':True}),(sensitive,[]));req.assert_not_called()
            # Simulate a backend response indicating no safe reduction is available for plain prose.
            p='please explain Python';req.return_value={'proposal':p,'engines':[],'status':'no_safe_reduction'}
            # Assert caveman_proposal sends the request once and returns the unchanged prompt with empty engines.
            self.assertEqual(caveman_proposal(p,{'compression_consent':True}),(p,[]));req.assert_called_once()
            # Simulate a TimeoutError from the backend API and confirm graceful fallback to original LOGS.
            req.side_effect=TimeoutError();self.assertEqual(caveman_proposal(LOGS,{'compression_consent':True}),(LOGS,[]))
        # Confirm backend feature extraction preserves the raw LOGS string verbatim.
        self.assertEqual(features(LOGS,'s')[1],LOGS)
    # Verify that even if the binary classifies output as 'text', lossy rewrites are never authorized.
    def test_native_classification_does_not_authorize_loss(self):
        # Mock initial compress returning 'missing lines' as log, repetition returning SHORT, and detect returning 'text'.
        with patch('hybrid_compression.subprocess.run',side_effect=[response('missing lines','log'),response(SHORT),Mock(stdout=b'text\n')]):
            # Assert the safety validator still rejects the rewrite and keeps LOGS unchanged.
            self.assertEqual(self.c.compress(LOGS)['proposal'],LOGS)
    # Verify environment-configured timeout, concurrency semaphore, and character limits.
    def test_configurable_limits_and_busy(self):
        # Override timeout, concurrency, and max-char environment variables for this test block.
        with patch.dict('os.environ',{'COMPRESSION_TIMEOUT_SECONDS':'3','COMPRESSION_CONCURRENCY':'1','COMPRESSION_MAX_CHARS':'20'}):
            # Instantiate a compressor picking up those env limits and verify timeout and concurrency attributes.
            c=CavemanCompressor();self.assertEqual(c.timeout,3);self.assertEqual(c.concurrency,1)
            # Confirm prompts exceeding COMPRESSION_MAX_CHARS=20 are rejected with 'resource_limit'.
            self.assertEqual(c.compress(LOGS)['status'],'resource_limit')
            # Mock binary availability to reach the concurrency semaphore check.
            with patch.object(c,'status',return_value={'caveman_installed':True}):
                # Manually acquire the sole concurrency slot to simulate an in-flight compression job.
                c.slots.acquire()
                # Verify a concurrent compress call returns 'busy', then always release the slot in finally.
                try:self.assertEqual(c.compress('hello')['status'],'busy')
                # Release the acquired semaphore slot so no resource leaks after the assertion.
                finally:c.slots.release()
    # Verify caveman_proposal forwards accepted remote /api/compress proposals and engine metadata.
    def test_remote_return(self):
        # Mock compression_client.request to return a valid candidate compression payload.
        with patch('compression_client.request',return_value={'proposal':SHORT,'engines':['caveman'],'status':'candidate'}) as req:
            # Assert caveman_proposal returns (SHORT, ['caveman']) and targeted the '/api/compress' endpoint.
            self.assertEqual(caveman_proposal(LOGS,{'compression_consent':True}),(SHORT,['caveman']));self.assertEqual(req.call_args.args[0],'/api/compress')
    # Verify the IDE hook popup flow when the user accepts vs rejects a prompt compression suggestion.
    def test_popup_and_rewrite(self):
        # Enable compression consent in the simulated hook configuration.
        cfg={'compression_consent':True}
        # Stub backend HTTP calls for /api/analyse (returning a prompt_compression finding) and /api/decision.
        def request(path,data,config,timeout):
            # Return a synthetic prompt_compression finding with token savings when /api/analyse is called.
            if path=='/api/analyse':return {'findings':[{'kind':'prompt_compression','id':'f','reason':'test','comparison':{'before':{'input':data['tokens']},'potential_input_tokens_saved':data['tokens']-data['compressed_tokens']}}]}
            # Simulate a successful decision acknowledgement for all other API paths.
            return {'updated':1}
        # Mock caveman_proposal, request, and an accepted popup decision during a transform hook event.
        with patch.object(hook,'caveman_proposal',return_value=(SHORT,['caveman'])),patch.object(hook,'request',side_effect=request),patch.object(hook,'popup',return_value={'kind':'prompt_compression','status':'accepted_transform_requested'}) as popup:
            # Assert hook.main returns the compressed prompt in modifiedTransformedPrompt and showed the popup once.
            self.assertEqual(hook.main('transform',{'prompt':LOGS,'transformedPrompt':LOGS},cfg),{'modifiedTransformedPrompt':SHORT});popup.assert_called_once()
        # Repeat the transform hook call when the user rejects the compression popup.
        with patch.object(hook,'caveman_proposal',return_value=(SHORT,['caveman'])),patch.object(hook,'request',side_effect=request),patch.object(hook,'popup',return_value={'kind':'prompt_compression','status':'rejected'}):
            # Assert hook.main returns an empty dict so the user's prompt is left unmodified.
            self.assertEqual(hook.main('transform',{'prompt':LOGS,'transformedPrompt':LOGS},cfg),{})

# Allow running this test suite directly via `python tests/test_hybrid_compression.py`.
if __name__=='__main__':unittest.main()
