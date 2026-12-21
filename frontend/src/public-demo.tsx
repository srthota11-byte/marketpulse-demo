import { useEffect, useRef, useState } from 'react'
import { Activity, ArrowUpRight, ChartCandlestick, FlaskConical, ListChecks, Play } from 'lucide-react'
import fixture from '../fixtures/public-demo.json'
import checksumFile from '../fixtures/public-demo.sha256?raw'
import { PriceChart } from './components'
import { dateTime, money, short } from './format'
import { EquityChart, Ledger } from './workbench'
import { replaySummary } from './public-replay'
import './public-demo.css'

const sections = [
  ['guide', 'Guided demo', Play],
  ['anomaly', 'Anomaly evidence', Activity],
  ['models', 'Model comparison', FlaskConical],
  ['ranking', 'Daily ranking', ListChecks],
  ['portfolio', 'Portfolio replay', ChartCandlestick],
] as const
type Page = typeof sections[number][0]
type Symbol = keyof typeof fixture.market
type Ranker = keyof typeof fixture.ranking
type Cost = keyof typeof fixture.ranking.lambdarank.cases
type Provenance = typeof fixture.supervised.provenance

const checksum = checksumFile.trim().split(/s+/)[0]
const decimals = (value: number, digits = 2) => value.toFixed(digits)
const pct = (value: number) => `${decimals(value)}%`
const getPage = () => sections.find(([id]) => window.location.hash === `#/${id}`)?.[0] ?? 'guide'

function ProvenanceCard({ data }: { data: Provenance }) {
  return <details className="public-provenance">
    <summary>Configuration and fixture provenance</summary>
    <dl className="lab-meta">
      <dt>Evidence</dt><dd>Precomputed synthetic output from the local MarketPulse engine</dd>
      <dt>Configuration ID</dt><dd>{data.configuration_id}</dd>
      <dt>Dataset SHA-256</dt><dd>{data.dataset_sha256}</dd>
      <dt>Scored origins SHA-256</dt><dd>{data.origins_sha256}</dd>
      <dt>Source SHA-256</dt><dd>{data.source_sha256}</dd>
      <dt>Revision and seed</dt><dd>{data.model_revision} · {data.seed}</dd>
      <dt>Fixture SHA-256</dt><dd>{checksum}</dd>
    </dl>
  </details>
}

function Guide() {
  return <section className="lab-card public-guide">
    <h2>Follow an anomaly from observation to replay</h2>
    <ol>
      <li><a href="#/anomaly">Investigate unusual volume <ArrowUpRight size={16} /></a><p>Inspect a generated alert, its evidence, and the price and volume around detection.</p></li>
      <li><a href="#/models">Compare a supervised model <ArrowUpRight size={16} /></a><p>Compare saved logistic metrics with the matched event-frequency baseline.</p></li>
      <li><a href="#/ranking">Review a five-session ranking <ArrowUpRight size={16} /></a><p>See how LambdaRank and momentum ordered the same synthetic cross section.</p></li>
      <li><a href="#/portfolio">Replay the portfolio <ArrowUpRight size={16} /></a><p>Change costs, inspect drawdown, and look up the hypothetical trades.</p></li>
    </ol>
  </section>
}

function Anomaly({ symbol, choose }: { symbol: Symbol; choose: (symbol: Symbol) => void }) {
  const scene = fixture.market[symbol]
  const { bars, alert } = scene
  const candle = bars.candles.find((item) => item.end === scene.alert.security.end)
  return <>
    <section className="lab-card">
      <div className="lab-card-heading"><h2>{symbol}</h2><label>
        Example <select value={symbol} onChange={(event) => choose(event.target.value as Symbol)}>
          <option value="SIM-QUIET-VOLUME">Quiet price, unusual volume</option>
          <option value="SIM-SPIKE">Price and volume spike</option>
        </select>
      </label></div>
      <div className="lab-kpis">
        <section><span>Detected pattern</span><strong className="public-category">{scene.alert.category}</strong></section>
        <section><span>Detector score</span><strong>{decimals(scene.alert.score, 1)}</strong></section>
        <section><span>Alert-bar volume</span><strong>{candle ? short(candle.volume) : '—'}</strong></section>
      </div>
      <p className="lab-note">Generated alert · {dateTime(scene.alert.detected_at)}</p>
      <PriceChart data={bars} alerts={[alert]} rangeKey={symbol} linkAlerts={false} />
    </section>
    <section className="lab-card">
      <h2>Detection evidence</h2>
      <ul className="public-evidence">{scene.alert.reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
      <dl className="lab-meta">
        {Object.entries(scene.alert.components).map(([key, value]) => <div className="lab-meta-pair" key={key}>
          <dt>{key.replaceAll('_', ' ')}</dt><dd>{typeof value === 'number' ? decimals(value, 3) : '—'}</dd>
        </div>)}
      </dl>
    </section>
  </>
}

function Comparison() {
  const { metrics, baseline, provenance } = fixture.supervised
  const labels = { roc_auc: 'ROC-AUC', average_precision: 'Average precision', brier: 'Brier score', log_loss: 'Log loss' } as const
  return <section className="lab-card">
    <h2>Logistic regression vs. event frequency</h2>
    <p className="lab-note">Precomputed synthetic evaluation · {provenance.fit_origins} fit origins · {provenance.scored_origins} scored origins</p>
    <div className="lab-scroll" role="region" aria-label="Model comparison metrics" tabIndex={0}>
      <table><thead><tr><th>Metric</th><th>Logistic</th><th>Frequency baseline</th></tr></thead>
        <tbody>{Object.entries(labels).map(([key, label]) => {
          const k = key as keyof typeof labels
          return <tr key={k}><th scope="row">{label}</th><td>{decimals(metrics[k], 3)}</td><td>{decimals(baseline[k], 3)}</td></tr>
        })}</tbody>
      </table>
    </div>
    <ProvenanceCard data={provenance} />
  </section>
}

function RankerSelect({ ranker, choose }: { ranker: Ranker; choose: (ranker: Ranker) => void }) {
  return <label>Ranking method <select value={ranker} onChange={(event) => choose(event.target.value as Ranker)}>
    <option value="lambdarank">LightGBM LambdaRank</option><option value="momentum">20-session momentum</option>
  </select></label>
}

function Ranking({ ranker, choose }: { ranker: Ranker; choose: (ranker: Ranker) => void }) {
  const run = fixture.ranking[ranker]
  return <section className="lab-card">
    <div className="lab-card-heading"><h2>Cross-sectional ranking</h2><RankerSelect ranker={ranker} choose={choose} /></div>
    <p className="lab-note">Precomputed synthetic scores · 12 securities per date · Five-session outcome</p>
    <div className="lab-kpis">
      <section><span>Spearman IC</span><strong>{decimals(run.metrics.spearman_ic, 3)}</strong></section>
      <section><span>Precision at 4</span><strong>{pct(100 * run.metrics.precision_at_k)}</strong></section>
      <section><span>NDCG at 4</span><strong>{decimals(run.metrics.ndcg_at_k, 3)}</strong></section>
    </div>
    <h3>First evaluation session · {run.ranking_snapshot.date}</h3>
    <div className="lab-scroll" role="region" aria-label="Synthetic ranking rows" tabIndex={0}>
      <table><thead><tr><th>Rank</th><th>Security</th><th>Score</th><th>Portfolio selection</th></tr></thead>
        <tbody>{run.ranking_snapshot.rows.map((row) => <tr key={row.symbol}>
          <td>{row.rank}</td><th scope="row">{row.symbol}</th><td>{decimals(row.score, 5)}</td><td>{row.selected ? 'Selected' : '—'}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <ProvenanceCard data={run.cases[25].provenance} />
    <a className="button public-next" href="#/portfolio">Replay these selections <ArrowUpRight size={15} /></a>
  </section>
}

function Portfolio({ ranker, choose, cost, change }: {
  ranker: Ranker
  choose: (ranker: Ranker) => void
  cost: Cost
  change: (cost: Cost) => void
}) {
  const { cases } = fixture.ranking[ranker]
  const scenario = cases[cost]
  const { series, net, drawdown } = replaySummary(scenario.expected.initial, scenario.equity)
  const last = series.at(-1)!
  return <section className="lab-card">
    <div className="lab-card-heading"><h2>Hypothetical portfolio</h2><RankerSelect ranker={ranker} choose={choose} /></div>
    <p className="lab-note">Trades and closing marks were computed locally. This browser calculates returns and drawdown from those saved marks.</p>
    <div className="public-cost-control" role="group" aria-label="Transaction cost in basis points">
      {Object.keys(cases).map((bps) => <button key={bps} aria-pressed={String(cost) === bps} onClick={() => change(bps as Cost)}>{bps} bp</button>)}
    </div>
    <div aria-live="polite" className="lab-kpis">
      <section><span>Final equity</span><strong>{money(last.equity)}</strong></section>
      <section><span>Net change</span><strong>{pct(net)}</strong><small>Equal weight {pct(scenario.equal_weight_net_pct)}</small></section>
      <section><span>Maximum drawdown</span><strong>{pct(drawdown)}</strong></section>
    </div>
    <EquityChart key={`equity-${ranker}-${cost}`} marks={series} daily />
    <details><summary>Compare all modeled costs</summary>
      <div className="lab-scroll" role="region" aria-label="Transaction cost sensitivity" tabIndex={0}>
        <table><thead><tr><th>Round-trip cost</th><th>Net change</th><th>Max drawdown</th></tr></thead><tbody>
          {Object.entries(cases).map(([bps, c]) => {
            const point = replaySummary(c.expected.initial, c.equity)
            return <tr key={bps}><th scope="row">{bps} bp</th><td>{pct(point.net)}</td><td>{pct(point.drawdown)}</td></tr>
          })}
        </tbody></table>
      </div>
    </details>
    <Ledger key={`ledger-${ranker}-${cost}`} rows={scenario.ledger} daily />
    <ProvenanceCard data={scenario.provenance} />
  </section>
}

export function PublicDemo() {
  const [page, setPage] = useState<Page>(getPage)
  const [symbol, setSymbol] = useState<Symbol>('SIM-QUIET-VOLUME')
  const [ranker, setRanker] = useState<Ranker>('lambdarank')
  const [cost, setCost] = useState<Cost>('25' as Cost)
  const content = useRef<HTMLElement>(null)
  useEffect(() => {
    const navigate = () => {
      setPage(getPage())
      content.current?.focus()
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', navigate)
    return () => window.removeEventListener('hashchange', navigate)
  }, [])
  function reset() {
    setSymbol('SIM-QUIET-VOLUME')
    setRanker('lambdarank')
    setCost('25' as Cost)
    setPage('guide')
    window.location.hash = '#/guide'
    content.current?.focus()
  }
  return <div className="public-shell">
    <a href="#demo-content" className="skip" onClick={(event) => {
      event.preventDefault()
      content.current?.focus()
    }}>Skip to content</a>
    <header className="public-top">
      <a className="brand" href="#/guide"><span className="brand-icon"><Activity size={21} aria-hidden="true" /></span>MarketPulse</a>
      <button type="button" onClick={reset}>Reset demo</button>
    </header>
    <div className="public-body">
      <nav className="lab-tabs" aria-label="Demo navigation">
        {sections.map(([id, label, Icon]) => <a key={id} href={`#/${id}`} aria-current={page === id ? 'page' : undefined}>
          <Icon size={16} aria-hidden="true" /> {label}
        </a>)}
      </nav>
      <main id="demo-content" ref={content} tabIndex={-1} className="public-content">
        <div className="mode-banner"><FlaskConical size={16} aria-hidden="true" /> Synthetic evidence · Browser-only demonstration</div>
        <header className="lab-header public-heading">
          <div><h1>{page === 'guide' ? 'From market anomaly to portfolio replay' : sections.find(([id]) => id === page)?.[1]}</h1>
            <p>{page === 'guide'
              ? 'Explore the evidence behind an alert, compare models and inspect hypothetical portfolio decisions.'
              : 'The browser uses verified, precomputed synthetic fixtures. Model training runs in the full local application.'}</p>
          </div>
        </header>
        {page === 'guide' && <Guide />}
        {page === 'anomaly' && <Anomaly symbol={symbol} choose={setSymbol} />}
        {page === 'models' && <Comparison />}
        {page === 'ranking' && <Ranking ranker={ranker} choose={setRanker} />}
        {page === 'portfolio' && <Portfolio ranker={ranker} choose={setRanker} cost={cost} change={setCost} />}
      </main>
      <footer className="app-footer"><span>Generated market data and hypothetical trades</span><a href="./THIRD_PARTY_NOTICES.txt">Third-party notices</a></footer>
    </div>
  </div>
}
