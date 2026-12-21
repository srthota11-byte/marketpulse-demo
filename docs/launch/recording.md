# Record the MarketPulse recruiter walkthrough

Record only the synthetic demo using QuickTime Player or the macOS screenshot toolbar. The video stays local for review before any upload.

## Prepare two browser tabs

From this extracted source root, build the full local terminal with the optional ranker:

```sh
uv sync --locked --extra ranking --python 3.12.16
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run build
export MARKETPULSE_OPENMP_DIR="$(brew --prefix libomp)/lib"
demo_root="$(mktemp -d)"
uv run --no-sync --offline marketpulse demo \
  --db "$demo_root/market.sqlite3" --lab-dir "$demo_root/experiments"
```

Use the trusted libomp directory already configured on this Mac if it differs from Homebrew. Check the model selector offers LambdaRank before recording. Open the [full local guide](http://127.0.0.1:8765/#/guide) in the first tab.

In a second terminal, preview the exact Pages artifact:

```sh
preview_root="$(mktemp -d)"
python3 scripts/verify_pages_archive.py "$preview_root/marketpulse-demo"
python3 -m http.server 8080 --bind 127.0.0.1 --directory "$preview_root"
```

Open the [local preview of the browser demo](http://127.0.0.1:8080/marketpulse-demo/#/guide) in the second tab. Hide bookmarks and unrelated tabs, select Do Not Disturb, and capture just the demo window or browser content. Avoid showing terminal history, user settings, account details, or other workspaces.

## Record 90 seconds

| Time | Action and narration |
| --- | --- |
| 0–12 s | Open the browser guide. “MarketPulse links anomaly evidence to model evaluation and hypothetical portfolios.” |
| 12–27 s | Show the quiet-volume alert and move the chart selection one bar. “This detector flag comes from unusual volume in generated data.” |
| 27–42 s | Switch to the local lab, click Run experiment, then show logistic versus frequency. “The local worker trains and evaluates a supervised model on chronological synthetic data.” |
| 42–59 s | Open daily ranking in the local app, choose LambdaRank and submit. “LightGBM trains on decision-day groups and scores a held-out panel.” |
| 59–73 s | Show the portfolio chart and expand cost sensitivity. “The account models whole shares, cash, and traded-notional fees.” |
| 73–84 s | Open experiment history, select the ranking run and choose Rerun saved configuration. “The registry preserves the setup and data digests.” |
| 84–90 s | Display the architecture section in the README. “The public demo displays verified saved results. The local terminal runs the workers.” |

Save a local MP4, watch it once for visible personal information and unsupported statements, and ask for separate approval before uploading it. Press Ctrl+C in the two terminal windows to stop the preview and full app. [Five-minute engineering walkthrough and resume evidence](../phase28b/presentation.md)
