# MarketPulse v1.1.0 release notes draft

MarketPulse is a local engineering portfolio project with a static synthetic browser demo and a credential-free local research terminal.

## Included

- Guided anomaly evidence with interactive price and volume charts.
- Supervised model comparison, optional local LightGBM LambdaRank, and momentum fallback.
- Whole-share portfolio replay, transaction-cost sensitivity and drawdown inspection.
- Bounded asynchronous workers, saved experiment configuration, cancellation, and reproduction.
- A static browser build that displays reviewed synthetic outputs and computes return and drawdown in the browser.

## Qualification

The source and browser packages will ship with SHA-256 checksums and exact file manifests. [Installation and verification](../phase28b/install.md) · [Security boundary](../phase28b/security.md) · [Recording runbook](recording.md)

The browser demo uses synthetic inputs. It is not a service for arbitrary training. The local application is intended for a trusted operator. Hosted regression tests, the browser artifact verification and the Docker smoke test passed on the initial public commit. The Python dependency audit flagged [CVE-2026-92786](https://osv.dev/vulnerability/CVE-2026-92786) in the optional LightGBM 4.7.0 ranking extra. The approved browser archive contains saved synthetic outputs and ships no LightGBM runtime. Historical strategy research did not qualify the strategy for advancement.

The stable release remains pending a clean full dependency audit, hosted CI on the release commit, signed-out Pages verification, and the final source and browser asset checksums. The Pages workflow verifies the browser job and publication scans for the exact commit and verifies the archive again before deployment.
