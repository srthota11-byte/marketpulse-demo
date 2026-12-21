# MarketPulse security

## Supported builds

Review and test against the latest local 1.0 release candidate. RC.2 is the security review baseline. RC.1 remains available as a historical checkpoint. There is no public support commitment or hosted service.

## Deployment boundary

Run MarketPulse on a trusted single-user machine. The production listener and development defaults bind to loopback. Open the application using the printed localhost address. The API restricts loopback authorities and browser origins and checks an application header on writes. The boundary limits ordinary cross-origin browser access. Programs running as the same user retain local access. Keep the service off shared networks and public tunnels.

Use the pinned toolchain in the README and the locked Python and frontend dependencies. Run the synthetic demo in a fresh workspace to review it without credentials or private data.

## Credentials and data

- Set provider credentials through your local process environment or a private environment file loaded explicitly with `uv run --env-file`. Use owner-only permissions on POSIX systems. Windows users should restrict the file's ACL to the operator.
- Keep credentials, private databases, provider permissions, manifests, and authentic market outputs out of commits, frontend assets, screenshots and shared reports.
- Treat EDGAR request contact information as private operator data. Use only an approved contact and the prescribed provider endpoint.
- Review rights separately for retention, analysis, displays, redistribution and training. Keep third-party market and news data out of publication artifacts unless covered by permission.
- SQLite stores local records in plaintext. Restrict filesystem access, enable OS volume encryption if appropriate, and back up with SQLite's backup interface. [Local storage guide](docs/local-storage.md)

## Reporting a concern

Use a private reporting channel approved by the repository owner. Before publication the owner should choose and document that channel. Include the version, affected area, and impact in the initial report. Remove credentials, personal data and private market information. Share sensitive technical details only through the approved channel.

[Threat model](docs/threat-model.md) · [Supply-chain review](docs/phase-11-supply-chain.md) · [Publication procedure](docs/publication.md)
