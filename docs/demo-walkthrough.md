# Explore MarketPulse with synthetic data

[Launch the demo](../README.md#quick-start) and open [Market overview](http://127.0.0.1:8765/#/overview). The synthetic label applies to the observations and disclosures in this walkthrough. The fixture runs through the application's real persistence, statistical detectors, API, and interface.

1. **Review an alert.** In **Anomaly scanner**, choose a high-score price or volume anomaly. Inspect the features and timestamps that explain the score. Open **Stock investigation** to compare the saved evidence with the candlestick and volume history. Use the chart's left and right arrow keys to inspect bars.
2. **Trace the event and its disclosures.** Open the event timeline from the alert, then compare it with **Catalyst intelligence**. Look for the source, filing classification, and separate publication, acceptance, and receipt timestamps. Later or uncertain context remains visible as such.
3. **Try the local inbox.** Open **Watchlists** and create a list from synthetic symbols. Configure an alert rule in **Notifications** and use **Send test** to confirm the local delivery flow. The test notice carries its own label.
4. **Compare detector evidence.** Open **Research** to see the fixture's evaluation, replay history, and coverage. Check the event definition, information cutoff, alert budget, and chronological split before comparing metrics. **System health** shows local database and recorder status.
5. **Review a simulated portfolio.** Generate the fictional Strategy Lab report below. Open **Quantitative research → Research → Strategy Lab**, select **Open report**, and choose the generated JSON file. Select **Portfolio results** to compare gross and net outcomes, cost and delay scenarios, benchmark returns, equity and drawdown, and the evaluation partitions. Select **Qualification** to see why candidates advanced or were rejected.
6. **Inspect Movement Intelligence.** Return to **Movement Intelligence**, the default view for this report. Compare the direction-neutral movement rule with the momentum baseline. Review the alert budget, precision, recall, and false alerts per session in one view. Check the evidence timeline to see whether a flag arrived strictly before the movement began.

```sh
uv run --locked --offline python scripts/build_research_demo.py \
  --out local/marketpulse-demo/integrated-research.json
```

The report stays in the browser when opened through the file picker. Use a new filename when generating another export. Press Ctrl+C in the terminal to stop the demo. To reset workspace settings, launch against an unused demo database filename.

[Synthetic screenshots](demo-gallery.md) · [Operator guide for an authorized live session](daily-monitoring.md)
