# Design: MarketPulse

MarketPulse uses one system for local market monitoring, investigation, and research.

## System

- Genre: modern-minimal
- Shape: app screen
- Theme: Console, graphite
- Axes: dark / grotesk sans / amber
- Signature: the ranked signal ledger and its selected-alert evidence rail

## Tokens

[Tokens](frontend/src/tokens.css) are the source of truth. Ground, work surfaces, and recessed plots use the three paper levels. Ink, secondary ink, and muted text set reading order. Panel seams use the quiet rule. Controls use the stronger rule. Amber marks a selected action or anomaly requiring attention. Blue identifies source context and measured traces. Green and red indicate price direction, with signed values. Severity, freshness, availability, and quality also carry text.

Host Grotesk is the reading and control face. Atkinson Hyperlegible Mono with tabular figures is reserved for measurements, prices, scores, and timestamps. Financial tables use consistent numeric alignment.

## Layout and controls

- Use small radii, no panel shadows, and seams between related views.
- Use the primary fill once per action group. Secondary controls share its height, outline, and focus ring.
- Scanner uses a ledger and evidence rail. Investigation uses the full-width chart ahead of evidence. Research uses method comparisons, with dataset and study boundaries explicit.
- Desktop layout changes at 1200px. At 960px the navigation folds and paired detail panes stack. At 640px prioritize the active task and keep table overflow inside its scroll region.

## Motion and charts

Use short color transitions and honor reduced motion. Prefer price and volume charts backed by the loaded source. Use readable axes, signed changes, labels on event markers, and textual access to the latest measurements. Retain original detection timestamps and separate them from the latest receipt.

## Exports

[Tokens](frontend/src/tokens.css) and the shared [base](frontend/src/base.css).
