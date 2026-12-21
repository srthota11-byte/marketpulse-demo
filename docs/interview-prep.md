# MarketPulse technical interview guide

## 30-second explanation

I built MarketPulse as an AI-assisted portfolio project for investigating unusual market activity. Python validates and versions each timed observation, then saves the features and reporting clock behind each statistical alert. A local FastAPI and React terminal connects the scanner to charts, events, and corporate disclosures. A separate research workspace lets me reproduce a result under explicit assumptions and compare it with simpler alternatives.

## Two-minute explanation

The core engineering question was how to reconstruct an alert after a provider sends a correction. SQLite retains original observations and later versions. A replay chooses the version available at a specified point in time. The runtime records finished bars, uses earlier context for features, and preserves which data and rule version produced each alert. A supervising process can recover independently of the browser, while a writer lease and notification deduplication protect the local state.

The UI distinguishes an observation, a persistent event, and an inbox delivery. A disclosure can add useful context when the security identity and times align. Its acceptance time, public availability, and local receipt are separate, and a later disclosure leaves the original statistical evidence intact.

Research is a different question. An anomaly score identifies unusual conditions now. A prediction needs a future outcome definition, measured comparative performance, and suitably early information. A trade simulation adds costs, entry rules, capital constraints, and execution uncertainty. I kept those layers explicit and retained the failures. The demonstration runs offline on synthetic fixtures.

## Questions to practice

| Question | Points to explain |
| --- | --- |
| Why does anomaly detection differ from prediction? | A trailing comparison can establish that an observation was unusual. Predictive evaluation requires future labels derived independently, an as-of decision, controls, and uncertainty on unseen dates. Even a movement forecast can be direction-neutral. |
| What prevents look-ahead? | Completed, eligible observations are ordered by availability. Features use prior or currently eligible versions, selection is frozen before later evaluation, and embargoes or session partitions separate overlapping outcomes. Modeled historical availability is labeled separately from actual live receipt. |
| How are corrections handled? | Identical overlapping polls are deduplicated. A changed observation is a separate, timestamped version. Conflicts at the same version key fail validation. The latest chart can use a newer version while recorded alerts retain their original evidence. |
| Why can an initially profitable simulation fail on larger validation? | A sparse initial sample can be driven by a few correlated events. A selloff, rebound, or broad market move can look like signal value until compared on matching times. Larger chronological tests expose sensitivity to the date range, overlap, simple baselines, and modeled entry assumptions. |
| How do costs affect the experiment? | Start from the first eligible opening proxy after availability. Apply round-trip cost scenarios, include idle cash and position limits, and compare the same benchmark windows. Missing prices or unsupported fills stay unresolved. Changing cost or delay can erase a small gross result. |
| What justified rejecting a candidate? | Check minimum sample and paired support, costs and delay, relative performance, concentrated gains, and grouped uncertainty. A sign change after costs or an interval covering zero is reason to withhold an advancement claim. |
| Why defer ML? | Useful labels and statistically independent evidence must precede model selection. Calibration, fitting, artifact retention, and publication require separate rights. A learned model should start from a comparison against simpler rules on a locked, auditable protocol. |
| What protected the operational setup? | Use separate research worktrees and archival databases. Bind the terminal to loopback, bound local data and export handling, and keep private inputs outside the release snapshot. Do not tune a live rule with retrospective outputs. |
| What did you personally verify? | Be ready to trace one feature, replay cutoff, alert, or deduplication case. Identify the tests you ran, assumptions you reviewed, and how the synthetic browser demo differs from a provider-backed session. |

## Discuss AI assistance accurately

Describe your role in defining requirements, selecting trade-offs, reviewing implementation, and checking evidence. Name the parts an assistant helped implement or test. Use examples you can explain and reproduce. Share synthetic examples when actual provider records or private derived results are outside the approved distribution scope.

[Architecture](architecture.md) · [Strategy evaluation](strategy-lab.md) · [Movement Intelligence](movement-intelligence.md) · [Demo walkthrough](demo-walkthrough.md)
