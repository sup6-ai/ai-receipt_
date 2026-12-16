# ==============================================================================
# File: tests/test_release.py
# Purpose: End-to-end release integration test for the backend and integration
#          SDK/bridge against a live local Uvicorn HTTP server.
# Responsibilities:
#   - Boot an isolated FastAPI backend on an ephemeral localhost port with a
#     temporary SQLite database and clean environment variables.
#   - Verify multi-organisation/team registration, device pairing, and RBAC
#     restrictions on publishing team answers.
#   - Verify cross-user team answer reuse, context/consent isolation, duplicate
#     receipt idempotency, and counting of live provider calls.
#   - Verify device revocation, bridge credential switching, and clean logout.
# ==============================================================================
"""Local multi-account test with genuine HTTP and a counting provider fixture."""

# Standard library modules for JSON handling, OS/process control, unittest,
# temporary directories, secure passwords, ephemeral TCP ports, and HTTP errors.
import json, os, sys, subprocess, unittest, time, tempfile, secrets, socket, urllib.error
# Path gives us clean, cross-platform filesystem path manipulation.
from pathlib import Path
# patch lets us redirect module-level config paths to temporary test files.
from unittest.mock import patch

# Resolve the repository root directory (one level above the tests/ folder).
root = Path(__file__).resolve().parents[1]


# TestCase grouping the full multi-account HTTP release workflow.
class Release(unittest.TestCase):
    # Test device pairing/revocation, team-answer sharing, receipt deduplication,
    # and switching active accounts via the extension bridge.
    def test_device_switch_and_shared_reuse(self):
        # Add the integration/ directory to sys.path so we can import the client
        # SDK, extension bridge, and prompt fingerprinting helpers.
        sys.path.insert(0, str(root / "integration"))
        # Import the local HTTP client wrapper, SDK executor, and extension bridge.
        import client, sdk, extension_bridge as bridge
        # Import the deterministic prompt fingerprinting helper for reuse payloads.
        from analysis_rules import fingerprint

        # Create a temporary directory to hold the isolated SQLite DB, match key,
        # and simulated device config file for the duration of this test.
        with tempfile.TemporaryDirectory() as tmp:
            # Define the SQLite database file path inside the temporary directory.
            db = Path(tmp) / "test.db"
            # Bind a temporary TCP socket on port 0 so the OS assigns an unused port.
            with socket.socket() as sock:
                # Ask localhost for any free ephemeral port.
                sock.bind(("127.0.0.1", 0))
                # Record the assigned port number so Uvicorn and our HTTP client match.
                port = sock.getsockname()[1]
            # Copy the current environment so we can sanitize external service vars
            # without mutating the parent test process environment.
            env = os.environ.copy()
            # Remove external Redis, Postgres, ML model, and key settings so the
            # server runs completely self-contained against local SQLite.
            for k in (
                "REDIS_URL",
                "POSTGRES_PASSWORD",
                "ROUTER_MODEL_DIR",
                "REFERENCE_REFRESH",
                "MATCH_EMBEDDING_MODEL_DIR",
                "PROMPT_MATCH_KEY_FILE",
            ):
                # Safely drop the variable if it happened to be set in the shell.
                env.pop(k, None)
            # Point the backend subprocess at the temporary SQLite file and key file.
            env.update(
                DATABASE_URL="sqlite:///" + str(db),
                PROMPT_MATCH_KEY_FILE=str(Path(tmp) / "key"),
            )
            # Launch the FastAPI app via Uvicorn in a real subprocess for genuine HTTP.
            server = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "main:app",
                    "--port",
                    str(port),
                    "--log-level",
                    "error",
                ],
                cwd=root / "backend",
                env=env,
            )
            # Ensure the server subprocess is always terminated even if assertions fail.
            try:
                # Base connection dictionary containing the live server URL.
                base = {"url": f"http://127.0.0.1:{port}"}

                # Helper to send JSON API requests to /api/<route> as a given user/device.
                def call(route, body=None, who=None, method=None):
                    # Delegate to integration/client.py using base URL if no auth dict given.
                    return client.request(
                        "/api/" + route, body, who or base, method=method
                    )

                # Poll the /api/health endpoint up to 120 times (12s max) until ready.
                for _ in range(120):
                    # Attempt a health check; exit the wait loop once the server responds.
                    try:
                        # Hit the health route to confirm Uvicorn is accepting connections.
                        call("health")
                        # Stop polling once the health check succeeds.
                        break
                    # Connection refused / socket errors mean Uvicorn is still booting.
                    except OSError:
                        # Wait 100ms before retrying the health endpoint.
                        time.sleep(0.1)
                # Generate a random strong password shared by all test user accounts.
                pw = secrets.token_urlsafe(24)

                # Helper to register either a new organisation owner or an invited team member.
                def register(name, org=None, team=None):
                    # Build the base registration payload with name, email, and password.
                    args = dict(name=name, email=name + "@example.org", password=pw)
                    # When org is provided, register as the founder/owner of that new org.
                    if org:
                        # Attach the organisation name to create a new tenant.
                        args.update(organisation=org)
                    # Otherwise, have the first org owner issue an invitation token first.
                    else:
                        # Request an invite for the Engineering department and target team.
                        args.update(
                            invite=call(
                                "invitations",
                                dict(department="Eng", team=team, email=args["email"]),
                                owner,
                            )["invite"]
                        )
                    # Register the user and merge the server URL with the returned auth data.
                    return base | call("register", args)

                # Helper to pair a device for a registered user and enable matching consent.
                def pair(who):
                    # Request a short-lived pairing code using the user's web session.
                    code = call("devices/pair-code", {}, who)["code"]
                    # Exchange the pairing code for device relay credentials and opt into matching.
                    return (
                        base
                        | call("devices/pair", {"code": code})
                        | dict(matching_consent=True)
                    )

                # Create Org "One" owner, two users in team Blue, one in team Green, and Org "Two".
                owner = register("Owner", "One")
                # Register Jan in Org One, Eng department, team Blue.
                a = register("Jan", team="Blue")
                # Register Feb in Org One, Eng department, team Blue (same team as Jan).
                b = register("Feb", team="Blue")
                # Register Mar in Org One, Eng department, team Green (different team).
                c = register("Mar", team="Green")
                # Register Apr as owner of a completely separate organisation "Two".
                other = register("Apr", "Two")
                # Pair one device for each of Jan, Feb, Mar, and Apr.
                first, second, third, foreign = map(pair, (a, b, c, other))
                # Enable cross-user answer repetition in Org One.
                call("settings", {"cross_user_repetition": True}, owner, "PUT")
                # Enable cross-user answer repetition in Org Two as well.
                call("settings", {"cross_user_repetition": True}, other, "PUT")
                # Define the test prompt that will be published and queried for reuse.
                prompt = "What is the approved format for issue titles?"
                # Build the lookup/publish payload containing the prompt fingerprint, context, and consent.
                payload = dict(
                    fingerprint=fingerprint(prompt), context="handbook/v1", consent=True
                )
                # Define the team-scoped answer metadata to attach to the published team answer.
                fields = dict(
                    department="Eng",
                    team="Blue",
                    lifetime_hours=1,
                    answer="Use a concise description of the issue.",
                )
                # Non-owner member `a` must be denied (HTTP 403) when trying to publish a team answer.
                with self.assertRaises(urllib.error.HTTPError) as denied:
                    # Attempt team-answer publication as regular member Jan.
                    call("team-answers", payload | fields, a)
                # Confirm the server rejected the unauthorised publication with 403 Forbidden.
                self.assertEqual(denied.exception.code, 403)
                # Publish the team answer legitimately as the organisation owner.
                publication = call("team-answers", payload | fields, owner)
                # Track every invocation of our mock LLM provider so we know when reuse bypassed it.
                calls = []

                # Counting provider fixture simulating an upstream LLM API response.
                def provider(**kw):
                    # Record the call arguments so assertions can count real executions.
                    calls.append(kw)
                    # Return a deterministic fixture completion with token usage metrics.
                    return dict(
                        model=kw["model"],
                        answer="Fixture answer",
                        request_id="one",
                        input_tokens=11,
                        output_tokens=2,
                    )

                # Helper to run sdk.execute with our fixture provider and reuse enabled.
                def execute(cfg, context="handbook/v1"):
                    # Execute the SDK pipeline with an answer reviewer that expects the team answer.
                    return sdk.execute(
                        prompt,
                        provider=provider,
                        platform="fixture",
                        model="test",
                        available_models=["test"],
                        session="s",
                        config=cfg,
                        complete_context=True,
                        context=context,
                        allow_reuse=True,
                        review_answer=lambda answer: answer==fields["answer"],
                    )

                # Both team Blue devices (Jan and Feb) must receive the published team answer via reuse.
                for cfg in (first, second):
                    # Verify sdk.execute returns the curated team answer rather than calling the provider.
                    self.assertEqual(execute(cfg)["answer"], fields["answer"])
                # Confirm the upstream provider was never called for those two reuse hits.
                self.assertEqual(calls, [])
                # Team Green (`third`) and Org Two (`foreign`) must NOT hit team Blue's answer.
                for cfg in (third, foreign):
                    # Verify /api/sdk/reuse reports hit=False for out-of-scope devices.
                    self.assertFalse(call("sdk/reuse", payload, cfg)["hit"])
                # Even an in-scope device must miss reuse when consent is explicitly False.
                self.assertFalse(
                    call("sdk/reuse", payload | {"consent": False}, first)["hit"]
                )
                # Changing context to handbook/v2 misses the v1 cache, calls provider, and logs a receipt.
                self.assertTrue(execute(first, "handbook/v2")["receipt"]["id"])
                # Confirm exactly one live provider call occurred for the context miss.
                self.assertEqual(len(calls), 1)
                # Resubmit the same (platform, request_id) receipt to verify idempotent deduplication.
                duplicate = call(
                    "sdk/receipt",
                    dict(
                        platform="fixture",
                        request_id="one",
                        model="test",
                        input_tokens=11,
                        output_tokens=2,
                    ),
                    first,
                )
                # Confirm the backend flags the second submission as a duplicate.
                self.assertTrue(duplicate["duplicate"])
                # Confirm the dashboard summary for Jan still counts only 1 call, not 2.
                self.assertEqual(call("dashboard", who=a)["summary"]["calls"], 1)
                # Have the owner delete the published team answer.
                call("team-answers/" + publication["id"], who=owner, method="DELETE")
                # Confirm team Blue's second device no longer gets a reuse hit after deletion.
                self.assertFalse(call("sdk/reuse", payload, second)["hit"])
                # Define a temporary device config path to test extension_bridge persistence.
                path = Path(tmp) / "device.json"
                # Redirect client and bridge storage paths into our temporary directory.
                with (
                    patch.object(client, "HOME", Path(tmp)),
                    patch.object(client, "CONFIG", path),
                    patch.object(bridge, "CONFIG", path),
                ):
                    # Save Jan's device (`first`) credentials through the extension bridge.
                    old = bridge.main("save", first)
                    # Enable routing_consent locally for the saved device.
                    client.save(client.load() | {"routing_consent": True})
                    # Look up Jan's registered device ID from the backend.
                    did = call("devices", who=a)[0]["id"]
                    # Revoke Jan's device on the server.
                    call("devices/" + did, who=a, method="DELETE")
                    # Confirm requests using the revoked device credentials now fail with 401.
                    with self.assertRaises(urllib.error.HTTPError) as stale:
                        # Attempt to fetch /api/me with the revoked device token.
                        call("me", who=first)
                    # Verify the HTTP error status code is 401 Unauthorized.
                    self.assertEqual(stale.exception.code, 401)
                    # Switch the local bridge config to Feb's device (`second`).
                    new = bridge.main("save", second)
                    # Confirm saving the new device issued/stored a different relay key.
                    self.assertNotEqual(new["relay_key"], old["relay_key"])
                    # Calling forget_revoked with the old relay key must return False since `second` is active.
                    self.assertFalse(
                        bridge.main("forget_revoked", {"key": old["relay_key"]})
                    )
                    # Confirm the persisted config now belongs to user `b` (Feb).
                    self.assertEqual(client.load()["user"]["id"], b["user"]["id"])
                    # Confirm switching users reset routing_consent back to False.
                    self.assertFalse(client.load()["routing_consent"])
                    # Disconnect the active device through the bridge.
                    bridge.main("disconnect", {})
                    # Confirm disconnecting deleted the local device config file.
                    self.assertFalse(path.exists())
            # Always stop the Uvicorn server subprocess when leaving the try block.
            finally:
                # Send SIGTERM/terminate to shut down the server cleanly.
                server.terminate()
                # Wait up to 10 seconds for the server process to exit completely.
                server.wait(timeout=10)
