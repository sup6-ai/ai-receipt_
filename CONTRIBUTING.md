# Contributing to AI Receipt

Thank you for helping improve AI Receipt. Contributions should be focused, testable, and careful with telemetry, prompt data, credentials, and tenant boundaries.

## Before you start

1. Read the [README](README.md) and [architecture guide](docs/ARCHITECTURE.md).
2. For larger changes, open an issue first to agree on the problem and expected behaviour.
3. Check whether the change belongs in a canonical source folder or a generated distribution copy. In particular, integration/ is the source of truth for the client runtime.

## Development workflow

1. Create a focused branch from main, for example feat/usage-export, fix/telemetry-parser, or docs/deployment-guide.
2. Keep each pull request limited to one logical change.
3. Add or update tests for behaviour changes.
4. Run the relevant checks from [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).
5. Update documentation when setup, configuration, permissions, data handling, or user-visible behaviour changes.
6. Open a pull request using the repository template and explain the motivation, implementation, and verification.

## Source ownership map

| Area | Canonical source |
| --- | --- |
| HTTP API, schemas, persistence, pricing, RBAC | backend/ |
| Local hooks, relay, client cache, desktop setup | integration/ |
| Web dashboard | frontend/ |
| VS Code extension host | vscode-extension/extension.js |
| Tests | tests/, frontend/tests/ |
| Architecture and operating instructions | docs/ and the root guides |

### Generated client files

Do not make a runtime fix only in vscode-extension/runtime/. Make the change in integration/, then run:

~~~bash
python build_clients.py
~~~

Review the generated changes before committing them. The script also refreshes the portable setup archive and VSIX distribution files under backend/downloads/.

## Pull request checklist

- [ ] The change solves one clearly described problem.
- [ ] Existing API contracts and database compatibility have been considered.
- [ ] Tests cover the changed behaviour; relevant test commands have been run.
- [ ] Documentation and configuration examples are updated.
- [ ] Generated runtime copies and packages are synchronised when applicable.
- [ ] No credentials, private keys, local databases, raw user prompts, or personal telemetry have been committed.
- [ ] Telemetry changes preserve tenant scoping and least-privilege access.
- [ ] Prompt processing, caching, and reuse changes preserve explicit consent and documented retention behaviour.
- [ ] Cost and carbon calculations state their assumptions and do not present estimates as audited facts.

## Commit messages

Use descriptive, action-oriented messages. Examples:

- fix: validate telemetry token counts
- feat: add scoped usage export
- docs: clarify local deployment setup

## Reporting a vulnerability

Do not disclose exploitable details, credentials, tokens, or private telemetry in a public issue. Follow [SECURITY.md](SECURITY.md).
