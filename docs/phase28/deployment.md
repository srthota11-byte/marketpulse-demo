# Deployment options

| Option | Infrastructure | Boundary |
| --- | --- | --- |
| Full local demo | One workstation, FastAPI/Uvicorn serving React, two owner-only SQLite stores and one CPU worker. Optional LightGBM needs a compatible OpenMP runtime. | Verified loopback workflow. One trusted operator, one job registry, no provider keys or upstream market access in demo mode. |
| Public synthetic showcase | A static showcase using approved screenshots, a recording and clearly identified output snapshots. An eligible free static host or existing hosting could serve this variant at $0. | Read-only experience. The current React terminal expects an API and is not a standalone interactive static app. |
| Public interactive demo | A separate named-preset API with signed session identity, per-session storage and expiry, isolated CPU worker containers, a capped queue, rate limits and abuse controls. Deny outbound network access and mount no credentials. | The local registry is single-user. Loopback checks do not provide internet authentication or tenant isolation. A durable $0 interactive deployment remains unverified. |

Use the verified local configuration for interviews. Static evidence offers a zero-infrastructure-compute proposal. Hosting, repository visibility changes and public deployment require separate authorization.
