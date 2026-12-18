"""Local multi-account test with genuine HTTP and a counting provider fixture."""

import json, os, sys, subprocess, unittest, time, tempfile, secrets, socket, urllib.error
from pathlib import Path
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]


class Release(unittest.TestCase):
    def test_device_switch_and_shared_reuse(self):
        sys.path.insert(0, str(root / "integration"))
        import client, sdk, extension_bridge as bridge
        from analysis_rules import fingerprint

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.db"
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            env = os.environ.copy()
            for k in (
                "REDIS_URL",
                "POSTGRES_PASSWORD",
                "ROUTER_MODEL_DIR",
                "REFERENCE_REFRESH",
                "MATCH_EMBEDDING_MODEL_DIR",
                "PROMPT_MATCH_KEY_FILE",
            ):
                env.pop(k, None)
            env.update(
                DATABASE_URL="sqlite:///" + str(db),
                PROMPT_MATCH_KEY_FILE=str(Path(tmp) / "key"),
            )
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
            try:
                base = {"url": f"http://127.0.0.1:{port}"}

                def call(route, body=None, who=None, method=None):
                    return client.request(
                        "/api/" + route, body, who or base, method=method
                    )

                for _ in range(120):
                    try:
                        call("health")
                        break
                    except OSError:
                        time.sleep(0.1)
                pw = secrets.token_urlsafe(24)

                def register(name, org=None, team=None):
                    args = dict(name=name, email=name + "@example.org", password=pw)
                    if org:
                        args.update(organisation=org)
                    else:
                        args.update(
                            invite=call(
                                "invitations",
                                dict(department="Eng", team=team, email=args["email"]),
                                owner,
                            )["invite"]
                        )
                    return base | call("register", args)

                def pair(who):
                    code = call("devices/pair-code", {}, who)["code"]
                    return (
                        base
                        | call("devices/pair", {"code": code})
                        | dict(matching_consent=True)
                    )

                owner = register("Owner", "One")
                a = register("Jan", team="Blue")
                b = register("Feb", team="Blue")
                c = register("Mar", team="Green")
                other = register("Apr", "Two")
                first, second, third, foreign = map(pair, (a, b, c, other))
                call("settings", {"cross_user_repetition": True}, owner, "PUT")
                call("settings", {"cross_user_repetition": True}, other, "PUT")
                prompt = "What is the approved format for issue titles?"
                payload = dict(
                    fingerprint=fingerprint(prompt), context="handbook/v1", consent=True
                )
                fields = dict(
                    department="Eng",
                    team="Blue",
                    lifetime_hours=1,
                    answer="Use a concise description of the issue.",
                )
                with self.assertRaises(urllib.error.HTTPError) as denied:
                    call("team-answers", payload | fields, a)
                self.assertEqual(denied.exception.code, 403)
                publication = call("team-answers", payload | fields, owner)
                calls = []

                def provider(**kw):
                    calls.append(kw)
                    return dict(
                        model=kw["model"],
                        answer="Fixture answer",
                        request_id="one",
                        input_tokens=11,
                        output_tokens=2,
                    )

                def execute(cfg, context="handbook/v1"):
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

                for cfg in (first, second):
                    self.assertEqual(execute(cfg)["answer"], fields["answer"])
                self.assertEqual(calls, [])
                for cfg in (third, foreign):
                    self.assertFalse(call("sdk/reuse", payload, cfg)["hit"])
                self.assertFalse(
                    call("sdk/reuse", payload | {"consent": False}, first)["hit"]
                )
                self.assertTrue(execute(first, "handbook/v2")["receipt"]["id"])
                self.assertEqual(len(calls), 1)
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
                self.assertTrue(duplicate["duplicate"])
                self.assertEqual(call("dashboard", who=a)["summary"]["calls"], 1)
                call("team-answers/" + publication["id"], who=owner, method="DELETE")
                self.assertFalse(call("sdk/reuse", payload, second)["hit"])
                path = Path(tmp) / "device.json"
                with (
                    patch.object(client, "HOME", Path(tmp)),
                    patch.object(client, "CONFIG", path),
                    patch.object(bridge, "CONFIG", path),
                ):
                    old = bridge.main("save", first)
                    client.save(client.load() | {"routing_consent": True})
                    did = call("devices", who=a)[0]["id"]
                    call("devices/" + did, who=a, method="DELETE")
                    with self.assertRaises(urllib.error.HTTPError) as stale:
                        call("me", who=first)
                    self.assertEqual(stale.exception.code, 401)
                    new = bridge.main("save", second)
                    self.assertNotEqual(new["relay_key"], old["relay_key"])
                    self.assertFalse(
                        bridge.main("forget_revoked", {"key": old["relay_key"]})
                    )
                    self.assertEqual(client.load()["user"]["id"], b["user"]["id"])
                    self.assertFalse(client.load()["routing_consent"])
                    bridge.main("disconnect", {})
                    self.assertFalse(path.exists())
            finally:
                server.terminate()
                server.wait(timeout=10)
