# Proposed GitHub presentation and release

**Repository name** `marketpulse`

**Description** Explainable market anomaly detection with statistical time-series analysis, point-in-time replay, and a local market intelligence terminal.

**Topics** `fastapi`, `react`, `typescript`, `sqlite`, `time-series`, `anomaly-detection`, `market-data`, `fintech`, `data-engineering`, `sec-edgar`

**README presentation** Lead with the synthetic scanner screenshot. Put the complete credential-free quick start above the architecture, research, and verification details. Link the screenshot to the gallery and link the launch section to the walkthrough. [README](../README.md) · [Gallery](demo-gallery.md) · [Walkthrough](demo-walkthrough.md)

**Release title** MarketPulse 1.0.0 Release Candidate 3

## Proposed release notes

MarketPulse combines price and volume anomaly detection, local monitoring infrastructure, historical replay, and contextual corporate disclosures. The offline demo uses synthetic observations and fictional disclosures through the same Python, SQLite, FastAPI, and React pipeline.

- Investigate ranked anomalies in the scanner, radar, candlestick chart, and persistent event timeline.
- Inspect original detector evidence, dated disclosure associations, and distinct source and local receipt times.
- Configure local watchlists and alert rules, and verify the inbox with an explicit test notification.
- Compare statistical detection methods against independently defined outcomes.
- Open synthetic Strategy Lab and Movement Intelligence reports locally. Review benchmark
  comparisons, gross and net results, execution sensitivity, false alerts, and timing uncertainty.
- Keep the observed detector evidence and correction history distinct from experimental qualification.
- Reproduce the build and demo from locked dependencies. Consult the verification report for local test, browser, build, and performance evidence.

Live IEX capture has private operational evidence. The full reliability qualification and locked prospective study remain open. The local candidate covers software and publication-snapshot verification. Only synthetic research examples are included. [Install and run](../README.md#quick-start) · [Performance](performance.md)

## Checklist for an eventual publication decision

- [ ] Confirm the intended release commit and tag match the report, green local checks, and approved release scope.
- [ ] Confirm the selected repository tree and every Git object or release attachment proposed for publication are cleared. Review prior docs and tags for private identifiers, referenced evidence, or machine-specific paths.
- [ ] Confirm that the published tree and archives omit credentials, real observations, private databases, restricted derived results, private configuration, and generated dependency or build trees.
- [ ] Spot-check the synthetic gallery, downloadable source, attribution, and dependency and asset notices. Verify any required notices ship with the distributed assets.
- [ ] Approve the project source-code license after reviewing ownership and the third-party terms. MIT is a compact permissive choice. Apache-2.0 is an alternative with an express patent grant and additional notice provisions. Existing data and asset terms apply independently. [MIT license](https://opensource.org/license/mit) · [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0)
- [ ] Obtain explicit owner approval before creating a repository, pushing, or making any material public.
- [ ] After authorization, verify the actual remote commit, release assets, and hosted CI result before reporting them as published or passed.

The GitHub description, title, and release notes are draft copy. The project has no new source-code license grant. See the findings and outstanding permissions before deciding what can be shared. [Security and licensing review](security-and-licensing.md)


## Proposed publication procedure

From the private repository, prepare and verify a fresh sibling directory. The builder uses a reviewed list of exact file paths, requires an unused destination outside the source tree, and creates a manifest with SHA-256 hashes.

```sh
python3 scripts/publication_snapshot.py build ../MarketPulse-public-rc3
python3 scripts/publication_snapshot.py verify ../MarketPulse-public-rc3
```

Review the manifest and independently test a copy of the snapshot using the README commands. Keep the delivery snapshot unchanged during testing so the manifest continues to cover exactly the reviewed files. Compare the final package archives and the frontend build with the reviewed source.

After the owner approves the source-code license, the exact snapshot, the proposed author identity, and publication itself, apply the approved license to a new reviewed snapshot and re-verify the manifest. Initialize a separate Git repository in the approved publication copy and check its initial commit, author information, and file list. Use only that new history when preparing the approved remote. Confirm its visibility, platform settings, and hosted CI outcome before announcing the release. The private repository and its original tags remain intact.
