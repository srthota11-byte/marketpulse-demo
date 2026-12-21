# Supply-chain and publication verification

## Dependency and build checks

The Phase 11 advisory checks on November 27, 2026 returned the following results. Runtime dependencies and development tools can have different exposure, so the lockfiles were also scanned with development dependencies included.

| Check | Coverage | Reported advisories |
| --- | --- | --- |
| pip-audit 2.10.1, PyPI | 45 Python runtime dependencies and 52 dependencies including development tools applicable on macOS with Python 3.12 | 0 |
| pip-audit 2.10.1, PyPI | All 54 third-party package/version pairs in the Python lock, including platform-specific entries | 0 |
| pip-audit 2.10.1, PyPI | Six packages in the independently resolved Hatchling build environment | 0 |
| npm audit 11.20.0 | Frontend production dependencies and a separate full lockfile scan including development dependencies, 244 total dependency entries | 0 |

No advisory identifiers appeared in these reports. The scans cover the versions and advisories reported at the time of the check. Future advisories, malicious but unreported upstream releases, and build-tool drift remain possible. The separate build environment audit covered the Hatchling resolution available at this check. Charting and font packages are in the frontend lock, with the license notices shipped in the build output. [Third-party notices](../frontend/public/THIRD_PARTY_NOTICES.txt) · [pip-audit](https://github.com/pypa/pip-audit) · [npm audit](https://docs.npmjs.com/cli/v11/commands/npm-audit/)

Bandit flagged SQL fragments, subprocess calls, and deterministic random number generators for manual review. SQL identifiers and fragments come from application constants or enumerated options, while data values use bound parameters. Subprocess calls use argument lists without a shell. Seeded generators drive synthetic fixtures and retry timing.

## Local software bills of materials

CycloneDX 1.5 inventories for Python and the frontend were generated from the resolved locks. The Python inventory contains 54 third-party components and the frontend inventory contains 244. Keep the generated files beside the review output until the owner approves the publication artifacts. [npm SBOM reference](https://docs.npmjs.com/cli/v11/commands/npm-sbom/)

```sh
uv export --locked --quiet --format cyclonedx1.5 -o /path/to/review/python.cdx.json
npm --prefix frontend sbom --package-lock-only --sbom-format cyclonedx > /path/to/review/frontend.cdx.json
```

## CI and archive checks

The GitHub workflow uses a read-only repository token with credential persistence disabled, commit-pinned actions, and a SHA-256-pinned Gitleaks binary. It runs on pull requests without privileged pull request events, uses no provider secrets or external market acquisition, and keeps generated output on the runner. The dependency-audit job queries public advisory services. The regression suite and demonstration use synthetic inputs. Hosted execution awaits an authorized repository.

The snapshot builder accepts only files named in the reviewed allowlist and creates a SHA-256 manifest. The package check compares the source distribution's complete file list and contents with the same allowlist and verifies the wheel's Python source and packaging metadata inventory. Allowlist additions need a content review and corresponding sdist coverage. [Publication procedure](publication.md) · [Verification workflow](../.github/workflows/verify.yml)
