# AI Receipt Connect 0.2.4

One-time installation for **local Windows desktop VS Code with Python 3.12 and the Windows `py` launcher**. This extension does not replace GitHub Copilot, act as a model gateway, or bypass Copilot subscriptions. It uses your existing AI Receipt dashboard account, local Python hooks and authenticated OTLP trace ingestion.

1. Install from VSIX using the Extensions view menu.
2. Open the developer workspace in VS Code. Open AI Receipt's Devices page in your browser and click **Connect VS Code**.
3. Allow the browser to open VS Code and confirm the server origin. Compare the displayed eight-character verification value with the original dashboard tab and click **Approve this device**. No manual pairing code or password is entered in VS Code.
4. Confirm the one-time account preferences. Automatic response caching and eligible same-team answer sharing are selected by default, but no new sharing permission is enabled until the connected member confirms. There is no per-answer sharing dialog for native hooks. Choose repository indexing and optional cloud-routing consent as needed. Choose the actual Copilot harness and approve workspace hook installation. Existing AI Receipt hook files can be backed up, not silently overwritten.
5. Fully exit VS Code and reopen normally from the Start menu, particularly if previously launched through `setup.py launch` (old environment variables may override settings).
6. Run **AI Receipt: Check connection** from the Command Palette. Submit a real Copilot prompt and verify a new receipt in the dashboard.

Commands: Open dashboard to connect, Configure current workspace, Optimisation preferences, Check connection, Disconnect this device. Authorisation does not prove telemetry has arrived. No provider-side model switch is guaranteed. Local legacy blocking is distinct from the newer Copilot transformation contract.

The extension bundles the V4 Python integration sources, not a Python interpreter or optional embedding weights. Device tokens use the existing Windows DPAPI vault. A local, random-port, capability-path relay sends only OTLP traces to the authenticated AI Receipt backend. The exporter is configured with content and identity capture disabled; if managed settings or inherited environment override those settings, resolve the conflict before enabling export. The relay does not proxy AI requests. The backend continues its metadata allowlist; the relay does not independently parse and redact every protobuf attribute. One Windows profile is intended for one connected member at a time. Do not share the local endpoint or commit generated hook files. Do not enable response caching for confidential work unless permitted by your organisation.

This is an unpublished development VSIX, not a Marketplace-signed production release. Live Windows installation and Copilot exporter verification are required. For an already paired account, installing 0.2.4 updates existing extension-managed runtime paths automatically and repairs unchanged extension-managed hook paths and missing submission hooks and keeps existing account preferences. No re-pairing is needed if the device session remains valid.
