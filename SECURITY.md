# Security policy

## Reporting a vulnerability

Please do not publish exploitable details, credentials, bearer tokens, private prompts, raw telemetry, or database contents in a public issue or pull request.

Use GitHub's private vulnerability reporting for this repository when it is enabled. Otherwise, contact the repository maintainers through a private channel and include:

- A concise description of the affected component and impact.
- The minimum steps needed to reproduce the issue, using synthetic data.
- A suggested mitigation, if known.

## Security-sensitive areas

Changes that affect any of the following require particular care:

- Authentication, password hashing, session tokens, device pairing, and secret storage.
- Organisation/department/team scoping and RBAC enforcement.
- OTLP ingestion, trace sanitisation, and local relay authentication.
- Prompt processing, semantic matching, cache visibility, consent, and retention.
- Database migrations, persistent encryption/HMAC keys, and deployment secrets.
- Model routing, compression, and any path that executes local tools or subprocesses.

## Safe development practices

- Never commit populated .env files, private keys, pairing tokens, local databases, or real user telemetry.
- Use synthetic prompts and test fixtures when writing tests or reporting issues.
- Preserve tenant boundaries and explicit consent checks.
- Document data-flow or retention changes in the relevant architecture documentation.
