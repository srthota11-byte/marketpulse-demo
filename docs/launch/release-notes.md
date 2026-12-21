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

The browser demo uses synthetic inputs. It is not a service for arbitrary training. The local application is intended for a trusted operator. Docker execution, hosted regression checks, and public accessibility must be reported from the actual authorized run. Historical strategy research did not qualify the strategy for advancement.

This draft does not announce a stable release. Before tagging, verify owner authorization and release rights, hosted CI on the published tree, the actual Pages artifact and URL, and the checksums of the final source and browser assets.
