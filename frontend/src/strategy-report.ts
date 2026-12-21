export const strategyReportSize = 10 * 1024 * 1024
export const strategyPartitions = ['development', 'validation', 'holdout'] as const
export const strategyEvidence = ['exploratory', 'synthetic', 'retrospective', 'prospective'] as const

export type StrategyPartition = (typeof strategyPartitions)[number]
type Evidence = (typeof strategyEvidence)[number]
type Row = Record<string, unknown>

type Metrics = {
  trade_count: number
  sessions: number
  gross_return: number | null
  net_return: number | null
  benchmark_relative_return: number | null
  benchmark_net_return?: number | null
  independent_sessions?: number
  win_rate: number | null
  average_gain: number | null
  average_loss: number | null
  profit_factor: number | null
  maximum_drawdown: number
  turnover: number
  capital_utilization: number | null
  expectancy?: number | null
  payoff_ratio?: number | null
  confidence_interval?: { lower: number; upper: number } | null
}

type Trade = {
  symbol: string
  session: string
  category: string
  side: string
  entry_at: string
  exit_at: string | null
  gross_return: number | null
  net_return: number | null
  benchmark_return: number | null
  entry_price: number
  exit_price: number | null
  features?: Row | null
} & Row

export type StrategyResult = {
  id: string
  label: string
  partition: StrategyPartition
  metrics: Metrics
  trades: Trade[]
  equity_curve: { at: string; equity: number }[]
  drawdown_curve?: { at: string; drawdown: number }[]
  by_category?: { category: string; count: number; net_return: number | null }[]
  by_session?: SessionResult[]
  sensitivity: { cost_bps: number; net_return: number | null }[]
  delay_sensitivity?: { delay_minutes: number; net_return: number | null }[]
  rejected?: unknown[]
  preview_counts?: { trades: number; rejected: number }
}

export type SessionResult = {
  session: string
  count: number
  net_return: number | null
}

export type CoverageCount = {
  expected: number
  observed: number
  coverage: number | null
}

type HistoricalCoverage = CoverageCount & {
  by_symbol: Record<string, CoverageCount>
  by_session: Record<string, CoverageCount>
}

type HistoricalRanking = {
  id: string
  label: string
  status: string
  reason: string
  validation_net_return: number | null
}

type HistoricalExperiment = {
  id: string
  label: string
  partition: StrategyPartition
  trade_count: number
  net_return: number | null
  cost_bps?: number
  delay_minutes?: number
}

export type HistoricalResearch = {
  coverage?: HistoricalCoverage | null
  rankings: HistoricalRanking[]
  experiments: HistoricalExperiment[]
  holdout_status?: string
}

export type PredictiveFact = {
  label: string
  detail: string
  value?: string | number | null
}

type PredictiveSecurity = {
  symbol: string
  market_cap: string | null
  sector: string | null
  liquidity: string | null
  status: string
}

type PredictiveCount = { label: string; count: number }

type PredictiveTrial = {
  id: string
  label: string
  status: string
  detail?: string
}

export type PredictiveResearch = {
  failure: PredictiveFact[]
  universe: {
    rows: PredictiveSecurity[]
    coverage: { category: string; count: number }[]
  }
  candidates: PredictiveTrial[]
  directional?: PredictiveFact[]
  feature_availability: { label: string; available: number; total: number }[]
  distributions: PredictiveCount[]
  return_horizons?: { minutes: number; rows: PredictiveCount[] }[]
  execution: PredictiveFact[]
  experiments: PredictiveTrial[]
  eligibility: { status: string; detail: string }
}

export type ResearchQualification = {
  cohort: string
  detail: string
  states: PredictiveFact[]
  movement: PredictiveFact[]
  decisions: PredictiveFact[]
  costs?: PredictiveFact[]
  subgroups?: PredictiveFact[]
}

export type MovementIntelligence = {
  cohort: string
  detail: string
  independent_status: string
  budgets: {
    budget: number
    policy: string
    precision: number | null
    recall: number | null
    false_per_session: number | null
    lead_seconds: number | null
  }[]
  comparisons: PredictiveFact[]
  horizons: PredictiveFact[]
  lead: PredictiveFact[]
  lead_distribution?: PredictiveCount[]
  calibration: {
    label: string
    count: number
    estimated: number | null
    observed: number | null
  }[]
  calibration_detail?: string
}

export type StrategyReport = {
  schema: 'marketpulse-strategy-lab-v1'
  evidence: Evidence
  evidence_catalog?: Partial<Record<StrategyPartition, Evidence>>
  sessions: string[]
  partitions?: Partial<Record<StrategyPartition, string[]>>
  historical?: HistoricalResearch
  predictive?: PredictiveResearch
  qualification?: ResearchQualification
  movement_intelligence?: MovementIntelligence
  results: StrategyResult[]
  limitations: string[]
}

function record(value: unknown): value is Row {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function list<T>(value: unknown, check: (item: unknown) => item is T): value is T[] {
  return Array.isArray(value) && value.every(check)
}

function text(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0 && value.length <= 2000
}

function finite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && Math.abs(value) <= 1e15
}

function optionalNumber(value: unknown): value is number | null {
  return value === null || finite(value)
}

function count(value: unknown): value is number {
  return finite(value) && Number.isSafeInteger(value) && value >= 0
}

function session(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(value).toISOString().startsWith(value)
  )
}

function timestamp(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})$/.test(value) &&
    Number.isFinite(Date.parse(value))
  )
}

function strategyMetrics(value: unknown): value is Metrics {
  if (!record(value)) return false
  const portfolioFields = ['maximum_drawdown', 'turnover']
  const tradeFields = [
    'gross_return',
    'net_return',
    'benchmark_relative_return',
    'win_rate',
    'average_gain',
    'average_loss',
    'profit_factor',
    'capital_utilization',
  ]
  return (
    count(value.trade_count) &&
    count(value.sessions) &&
    (value.independent_sessions === undefined || count(value.independent_sessions)) &&
    portfolioFields.every((key) => finite(value[key])) &&
    tradeFields.every((key) => optionalNumber(value[key])) &&
    ['expectancy', 'payoff_ratio', 'benchmark_net_return'].every(
      (key) => value[key] === undefined || optionalNumber(value[key]),
    ) &&
    (value.confidence_interval == null ||
      (record(value.confidence_interval) &&
        finite(value.confidence_interval.lower) &&
        finite(value.confidence_interval.upper) &&
        value.confidence_interval.lower <= value.confidence_interval.upper))
  )
}

function strategyTrade(value: unknown): value is Trade {
  return (
    record(value) &&
    text(value.symbol) &&
    session(value.session) &&
    text(value.category) &&
    text(value.side) &&
    timestamp(value.entry_at) &&
    (value.exit_at === null ||
      (timestamp(value.exit_at) && Date.parse(value.exit_at) >= Date.parse(value.entry_at))) &&
    optionalNumber(value.gross_return) &&
    optionalNumber(value.net_return) &&
    optionalNumber(value.benchmark_return) &&
    finite(value.entry_price) &&
    optionalNumber(value.exit_price) &&
    (value.features == null || record(value.features))
  )
}

function equityPoint(value: unknown): value is StrategyResult['equity_curve'][number] {
  return record(value) && timestamp(value.at) && finite(value.equity)
}

function drawdownPoint(value: unknown): value is NonNullable<StrategyResult['drawdown_curve']>[number] {
  return record(value) && timestamp(value.at) && finite(value.drawdown) && value.drawdown >= 0
}

function chronological(points: { at: string }[]) {
  return points.every((point, index) => !index || Date.parse(points[index - 1].at) <= Date.parse(point.at))
}

function categoryRow(value: unknown): value is NonNullable<StrategyResult['by_category']>[number] {
  return record(value) && text(value.category) && count(value.count) && optionalNumber(value.net_return)
}

function costRow(value: unknown): value is StrategyResult['sensitivity'][number] {
  return record(value) && finite(value.cost_bps) && value.cost_bps >= 0 && optionalNumber(value.net_return)
}

function delayRow(value: unknown): value is NonNullable<StrategyResult['delay_sensitivity']>[number] {
  return (
    record(value) &&
    finite(value.delay_minutes) &&
    value.delay_minutes >= 0 &&
    optionalNumber(value.net_return)
  )
}

function sessionResult(value: unknown): value is SessionResult {
  return record(value) && session(value.session) && count(value.count) && optionalNumber(value.net_return)
}

function partition(value: unknown): value is StrategyPartition {
  return strategyPartitions.some((role) => role === value)
}

function coverageCount(value: unknown): value is CoverageCount {
  return record(value) && count(value.expected) && count(value.observed) &&
    value.observed <= value.expected &&
    (value.coverage === null || (finite(value.coverage) && value.coverage >= 0 && value.coverage <= 1))
}

function historicalCoverage(value: unknown): value is HistoricalCoverage {
  return record(value) && record(value.by_symbol) && record(value.by_session) &&
    Object.entries(value.by_symbol).every(([symbol, coverage]) => text(symbol) && coverageCount(coverage)) &&
    Object.entries(value.by_session).every(([date, coverage]) => session(date) && coverageCount(coverage)) &&
    coverageCount(value)
}

function historicalRanking(value: unknown): value is HistoricalRanking {
  return record(value) && text(value.id) && text(value.label) && text(value.status) &&
    text(value.reason) && optionalNumber(value.validation_net_return)
}

function historicalExperiment(value: unknown): value is HistoricalExperiment {
  return record(value) && text(value.id) && text(value.label) && partition(value.partition) &&
    count(value.trade_count) && optionalNumber(value.net_return) &&
    (value.cost_bps === undefined || count(value.cost_bps)) &&
    (value.delay_minutes === undefined || count(value.delay_minutes))
}

function historicalResearch(value: unknown): value is HistoricalResearch {
  return record(value) && (value.coverage == null || historicalCoverage(value.coverage)) &&
    list(value.rankings, historicalRanking) && list(value.experiments, historicalExperiment) &&
    (value.holdout_status === undefined || text(value.holdout_status))
}

function predictiveFact(value: unknown): value is PredictiveFact {
  return record(value) && text(value.label) && text(value.detail) &&
    (value.value === undefined || value.value === null || text(value.value) || finite(value.value))
}

function researchQualification(value: unknown): value is ResearchQualification {
  return record(value) && text(value.cohort) && text(value.detail) &&
    list(value.states, predictiveFact) && list(value.movement, predictiveFact) &&
    list(value.decisions, predictiveFact) &&
    (value.costs === undefined || list(value.costs, predictiveFact)) &&
    (value.subgroups === undefined || list(value.subgroups, predictiveFact))
}

function movementRate(value: unknown): value is number | null {
  return value === null || (finite(value) && value >= 0 && value <= 1)
}

function nonnegativeMeasurement(value: unknown): value is number | null {
  return value === null || (finite(value) && value >= 0)
}

function movementBudget(value: unknown): value is MovementIntelligence['budgets'][number] {
  return record(value) && count(value.budget) && value.budget > 0 && text(value.policy) &&
    movementRate(value.precision) && movementRate(value.recall) &&
    nonnegativeMeasurement(value.false_per_session) && nonnegativeMeasurement(value.lead_seconds)
}

function movementCalibration(value: unknown): value is MovementIntelligence['calibration'][number] {
  return record(value) && text(value.label) && count(value.count) &&
    movementRate(value.estimated) && movementRate(value.observed) &&
    (value.count > 0 || value.observed === null)
}

function movementIntelligence(value: unknown): value is MovementIntelligence {
  return record(value) && text(value.cohort) && text(value.detail) &&
    text(value.independent_status) && list(value.budgets, movementBudget) &&
    new Set(value.budgets.map(({ policy, budget }) => JSON.stringify([policy, budget]))).size === value.budgets.length &&
    list(value.comparisons, predictiveFact) && list(value.horizons, predictiveFact) &&
    list(value.lead, predictiveFact) && list(value.calibration, movementCalibration) &&
    (value.calibration_detail === undefined || text(value.calibration_detail)) &&
    (value.lead_distribution === undefined || list(value.lead_distribution, predictiveCount))
}

function predictiveSecurity(value: unknown): value is PredictiveSecurity {
  return record(value) && text(value.symbol) && text(value.status) &&
    [value.market_cap, value.sector, value.liquidity].every((field) => field === null || text(field))
}

function predictiveCount(value: unknown): value is PredictiveCount {
  return record(value) && text(value.label) && count(value.count)
}

function predictiveTrial(value: unknown): value is PredictiveTrial {
  return record(value) && text(value.id) && text(value.label) && text(value.status) &&
    (value.detail === undefined || text(value.detail))
}

function predictiveFeature(value: unknown):
  value is PredictiveResearch['feature_availability'][number] {
  return record(value) && text(value.label) && count(value.available) && count(value.total) &&
    value.available <= value.total
}

function predictiveCoverage(value: unknown): value is PredictiveResearch['universe']['coverage'][number] {
  return record(value) && text(value.category) && count(value.count)
}

function predictiveHorizon(value: unknown): value is NonNullable<PredictiveResearch['return_horizons']>[number] {
  return record(value) && count(value.minutes) && value.minutes > 0 && list(value.rows, predictiveCount)
}

function predictiveResearch(value: unknown): value is PredictiveResearch {
  return record(value) &&
    list(value.failure, predictiveFact) &&
    record(value.universe) && list(value.universe.rows, predictiveSecurity) &&
    list(value.universe.coverage, predictiveCoverage) &&
    list(value.candidates, predictiveTrial) &&
    (value.directional === undefined || list(value.directional, predictiveFact)) &&
    list(value.feature_availability, predictiveFeature) &&
    list(value.distributions, predictiveCount) &&
    (value.return_horizons === undefined ||
      (list(value.return_horizons, predictiveHorizon) &&
        new Set(value.return_horizons.map((item) => item.minutes)).size === value.return_horizons.length)) &&
    list(value.execution, predictiveFact) &&
    list(value.experiments, predictiveTrial) &&
    record(value.eligibility) && text(value.eligibility.status) && text(value.eligibility.detail)
}

function strategyResult(value: unknown): value is StrategyResult {
  return (
    record(value) &&
    text(value.id) &&
    text(value.label) &&
    partition(value.partition) &&
    strategyMetrics(value.metrics) &&
    list(value.trades, strategyTrade) &&
    list(value.equity_curve, equityPoint) &&
    chronological(value.equity_curve) &&
    (value.drawdown_curve === undefined ||
      (list(value.drawdown_curve, drawdownPoint) && chronological(value.drawdown_curve))) &&
    (value.by_category === undefined || list(value.by_category, categoryRow)) &&
    (value.by_session === undefined || list(value.by_session, sessionResult)) &&
    list(value.sensitivity, costRow) &&
    (value.delay_sensitivity === undefined || list(value.delay_sensitivity, delayRow)) &&
    (value.rejected === undefined || Array.isArray(value.rejected)) &&
    (value.preview_counts === undefined ||
      (record(value.preview_counts) &&
        count(value.preview_counts.trades) &&
        value.preview_counts.trades >= value.trades.length &&
        count(value.preview_counts.rejected) &&
        value.preview_counts.rejected >= (Array.isArray(value.rejected) ? value.rejected.length : 0)))
  )
}

function knownEvidence(value: unknown): value is Evidence {
  return strategyEvidence.some((evidence) => evidence === value)
}

function strategyReport(value: unknown): value is StrategyReport {
  return (
    record(value) &&
    value.schema === 'marketpulse-strategy-lab-v1' &&
    knownEvidence(value.evidence) &&
    (value.evidence_catalog === undefined ||
      (record(value.evidence_catalog) &&
        Object.entries(value.evidence_catalog).every(
          ([partition, evidence]) => strategyPartitions.some((role) => role === partition) && knownEvidence(evidence),
        ))) &&
    list(value.sessions, session) &&
    (value.partitions === undefined || (record(value.partitions) &&
      Object.entries(value.partitions).every(([role, values]) => partition(role) && list(values, session)))) &&
    (value.historical === undefined || historicalResearch(value.historical)) &&
    (value.predictive === undefined || predictiveResearch(value.predictive)) &&
    (value.qualification === undefined || researchQualification(value.qualification)) &&
    (value.movement_intelligence === undefined || movementIntelligence(value.movement_intelligence)) &&
    list(value.results, strategyResult) &&
    value.results.length <= 200 &&
    new Set(value.results.map(({ id, partition }) => JSON.stringify([id, partition]))).size ===
      value.results.length &&
    list(value.limitations, text)
  )
}

export function parseStrategyReport(contents: string): StrategyReport {
  const data: unknown = JSON.parse(contents)
  if (!strategyReport(data)) throw new Error('Invalid Strategy Lab report')
  return data
}

type StrategyFile = Pick<File, 'name' | 'size'>
export function strategyFileError(file: StrategyFile) {
  if (!/\.json$/i.test(file.name)) return 'Choose a Strategy Lab report with a .json extension.'
  if (file.size === 0) return 'This file is empty. Choose a Strategy Lab export with results.'
  if (file.size > strategyReportSize) return 'Choose a report of 10 MiB or smaller.'
  return null
}
