# Two MarketPulse execution profiles

| Layer | Browser-only build | Full local application |
| --- | --- | --- |
| Entry | A separate Vite entry, relative assets and hash routes | Existing React terminal and typed FastAPI routes |
| Data | Committed synthetic fixture, verified against SHA-256 | Generated market fixture, or separately authorized local operator data |
| Learning | Display of verified saved logistic, frequency, momentum and LambdaRank results | Statistical baselines, logistic/ridge, momentum and optional CPU LambdaRank |
| Replay | Select saved ranker and cost, calculate returns and drawdown from closing equity, inspect chart and ledger | Simulate whole-share trading with modeled costs, cash, inventory and final liquidation |
| State | React selections or hash routes. Reset restores defaults. | Two owner-only SQLite stores and a bounded asynchronous worker registry |
| Networking | Static assets only. Browser CSP disallows connections. | Loopback API with Host, Origin, body size and concurrency boundaries |

The public build never imports the local application entry. Chart, portfolio visualization and ledger components are shared. It ships two price/volume scenes, one supervised model comparison and ten precomputed portfolio cases. The generator creates a fresh temporary synthetic market database, projects only the chart and alert fields, and executes the local experiment engine with fixed allowlisted configurations. Each experiment records its exact configuration ID and source, dataset and origin hashes. Browser queries only select fixtures or derive statistics. [Fixture and worker verification](install.md)

The local API submits normalized configs to an owner-only SQLite registry. A detached supervisor and single-worker lease bound the job process. Responses contain progress, terminal state and results. The engine builds features from data available at the decision point, fits only on earlier chronological partitions and applies the portfolio account to evaluation selections. [Actual data flow and worker contracts](../phase28/architecture.md)

The public deployment root contains only HTML, CSS, JavaScript, fonts, fixture evidence, checksums and notices. No API code is served there. A future public Python runner would require authenticated or signed sessions, namespaced state, a queue and quotas, isolated no-egress workers, identity/expiry checks and abuse testing. The existing local API is not the service for that deployment.
