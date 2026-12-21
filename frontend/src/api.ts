import { useEffect, useState } from 'react'

export interface Source {
  id: string
  provider: string
  feed: string
  price_basis: string
  frame: string
  segment: string
  kind: string
}
export interface Security {
  id: string
  symbol: string
  name: string | null
  source: Source
  price: number | null
  change: number | null
  relative_volume: number | null
  dollar_volume: number | null
  session: string | null
  observed_at: string | null
  end: string | null
  quality: string[]
}
export interface Candle {
  start: string
  end: string
  observed_at: string
  open: number
  high: number
  low: number
  close: number
  volume: number
}
export interface Bars {
  security: Security
  candles: Candle[]
  more: boolean
}
export interface Alert {
  id: string
  event_id: string
  namespace: string
  security: Security
  category: string
  severity: string
  score: number
  state: string
  detected_at: string
  event_first_detection: string
  processed_at: string
  latest_price: number | null
  latest_end: string | null
  reasons: string[]
  components: Record<string, number | null>
  mode: string
  catalyst?: {
    id: string
    category: string
    source: string
    headline: string
    published_at: string | null
  } | null
}
export interface Catalyst {
  id: string
  source: string
  source_id: string
  kind: string
  security_id: string | null
  symbol: string | null
  company: string | null
  headline: string
  summary: string | null
  url: string | null
  form: string | null
  items: string[]
  published_at: string | null
  provider_published_at: string | null
  accepted_at?: string | null
  filing_date?: string | null
  updated_at: string | null
  revision_observed_at?: string | null
  first_observed_at: string | null
  ingested_at: string
  attribution: string
  language: string | null
  restrictions: string | null
  synthetic: boolean
  classifications: {
    category: string
    evidence: string
    reason: string
    method: string
    version: string
    strength: string
  }[]
  revision: number
  speculative: boolean
}
export interface CatalystMatch {
  record: Catalyst
  timing: 'before_detection' | 'late_receipt' | 'after_detection' | 'uncertain'
  reason: string
  delta_minutes: number | null
}
export interface CatalystContext {
  matches: CatalystMatch[]
  limitations: string[]
  detection_at: string
}
export interface CatalystProvider {
  source: string
  status: string
  checked_at: string | null
}
export interface CatalystPreference {
  enabled: boolean
  category: string | null
  watchlist: string | null
}
export interface CatalystNotice {
  id: string
  record: Catalyst | null
  created_at: string
  test: boolean
}
export interface Event {
  id: string
  namespace: string
  symbol: string
  security_id: string
  source: Source
  category: string
  state: string
  first_detection: string
  latest_observation: string
  current_score: number
  peak_score: number
  quality: string[]
  mode: string
}
export interface Transition {
  state: string
  reason: string
  score: number
  known_at: string
  category: string
  observation?: string
  observed_at?: string
  config_id?: string
  detector?: string
  features?: Record<string, number | null>
  data_quality?: string[]
}
export interface EventDetail {
  event: Event
  alerts: Page<Alert>
  transitions: Page<Transition>
}
export interface Investigation {
  security: Security
  benchmark: Security | null
  features: Record<string, number | string | boolean | string[] | null> | null
  metadata: Record<string, string | null> | null
  actions: { kind: string; effective_session: string; known_at: string }[]
}
export interface ScanNotice {
  id: string
  symbol: string
  category: string
  severity: string
  delivered_at: string
  detected_at: string | null
  read_at: string | null
  status: string
  feed: string
  test: boolean
  mode: string
  evidence: string[]
}
export interface Watchlist {
  name: string
  symbols: string[]
  minimum_severity: 'low' | 'medium' | 'high'
  quiet: boolean
}
export interface Watchlists {
  items: Watchlist[]
  selected: string | null
}
export interface Page<T> {
  items: T[]
  total: number
  limit: number
  offset: number
}
export type Inbox = Page<ScanNotice> & { unread: number }
export interface System {
  version: string
  mode: string
  provider: string
  feed: string
  credentials_present: boolean
  permission_configured: boolean
  acquisition_status: string
  acquisition_error: string | null
  last_success: string | null
  last_receipt: string | null
  last_observation: string | null
  operating_state: string
  universe_scope: string | null
  delay_seconds: number | null
  expected_slots_in_poll: number | null
  missing_by_symbol: Record<string, number>
  request_rate: number | null
  requests_remaining: number | null
  monitored_symbols: string[]
  stale_symbols: string[]
  session: { status: string; reason?: string; opens_at?: string; closes_at?: string }
  recorder: { status: string; heartbeat?: string }
  session_health?: {
    process_id?: number
    last_timely_observation_end?: string
    last_successful_persistence?: string
    consecutive_failures?: number
    disconnected_seconds?: number
    session_expected?: number
    session_received?: number
    session_timely?: number
    session_missing?: number
  }
  detector_readiness?: Record<string, {
    status: string
    historical_observations?: number
    historical_expected?: number
    matched_volume_observations?: number
    required_volume_observations?: number
    contiguous_prior_observations?: number
    required_return_observations?: number
    latest_flags?: Record<string, boolean>
    eligible_categories?: string[]
    missing_reasons?: string[]
  }>
  database: string
  schema_version: number
  limitations: string[]
}
export interface Dataset {
  id: string
  provider: string
  feed: string
  start: string
  end: string
  complete_bars: number
  expected_bars: number
  timeframe: string
  coverage_by_symbol: Record<string, number>
}
export interface StudyIndex {
  id: string
  start: string
  end: string
  feed: string
  detector: string
  session_target: number
  minimum_coverage: number
  configuration_hash: string
}
export interface Study {
  plan: StudyIndex
  status: string
  qualified_sessions: number
  coverage_by_closed_session: Record<string, number>
  poll_records: number
  errors: number
  deviations: { at: string; note: string }[]
  downtime_intervals: { at: string; error: string }[]
}
export interface EvaluationIndex {
  id: string
  kind: string
  dataset: string | null
  coverage: number | null
  test_bars: number | null
  target_count: number | null
  eligible_scored_target_bars: number | null
  study_limitations: string[]
}
export interface Metrics {
  price_events: number
  bar_alerts: number
  alert_events: number
  strict_early: number
  timing: Record<string, number>
  early_precision: number | null
  early_recall: number | null
  timely_precision: number | null
  timely_recall: number | null
  bar_alerts_per_day: number
  false_alert_events_per_day: number | null
  median_early_trading_s: number | null
  clustered_95?: {
    early_precision: number[] | null
    early_recall: number[] | null
    security_clusters: number
    session_clusters: number
  }
  early_recall_wilson?: number[] | null
  strictly_early_trading_lead_s?: number[]
}
export interface Evaluation extends EvaluationIndex {
  operating_points: { budget: number; profiles: Record<string, Record<string, Metrics>> }[]
}
export interface Replay {
  id: string
  created_at: string
  dataset: string[]
}
export interface ResearchIndex {
  datasets: Dataset[]
  evaluations: EvaluationIndex[]
  studies: StudyIndex[]
  replays: Replay[]
}

export function url(path: string, query: Record<string, string | number | boolean | null | undefined> = {}) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  return '/api/' + path + (search.size ? '?' + search : '')
}

export async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      ...(init.method ? { 'X-MarketPulse-Client': 'terminal' } : {}),
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...init.headers,
    },
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null
    const detail = body?.detail
    throw new Error(typeof detail === 'string' ? detail : `Request failed (${response.status})`)
  }
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T)
}

export interface Resource<T> {
  data: T | null
  error: string | null
  loading: boolean
  updated: number | null
  reload: () => void
}

export function useResource<T>(path: string | null, period = 0): Resource<T> {
  const [revision, setRevision] = useState(0)
  const [snapshot, setSnapshot] = useState<{
    path: string | null
    data: T | null
    updated: number | null
    error: string | null
  }>({
    path: null,
    data: null,
    updated: null,
    error: null,
  })
  useEffect(() => {
    if (!path) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const controller = new AbortController()
    async function refresh() {
      try {
        const data = await call<T>(path!, { signal: controller.signal })
        if (!cancelled) setSnapshot({ path, data, updated: Date.now(), error: null })
      } catch (error) {
        if (!cancelled)
          setSnapshot((previous) => ({
            path,
            data: previous.path === path ? previous.data : null,
            updated: previous.path === path ? previous.updated : null,
            error: error instanceof Error ? error.message : 'Connection unavailable',
          }))
      } finally {
        if (period && !cancelled)
          timer = setTimeout(
            () => {
              void refresh()
            },
            document.hidden ? period * 4 : period,
          )
      }
    }
    void refresh()
    return () => {
      cancelled = true
      controller.abort()
      clearTimeout(timer)
    }
  }, [path, period, revision])
  const current = snapshot.path === path ? snapshot : { data: null, error: null, updated: null }
  return {
    ...current,
    loading: !!path && !current.data && !current.error,
    reload: () => setRevision((value) => value + 1),
  }
}

export interface Candidate {
  symbol: string
  security_id: string
  end: string
  observed_at: string
  price: number
  recent_return: number | null
  relative_volume: number | null
  dollar_volume: number
  warmup_bars: number
  state: string
}

export interface DiscoveryStatus {
  source_id: string | null
  scope: string | null
  provider: string | null
  feed: string | null
  mode: string | null
  universe_size: number
  candidates: Candidate[]
}

export interface AlertRule {
  enabled: boolean
  min_score: number
  min_relative_volume: number
  min_abs_return: number
  min_dollar_volume: number
  category: string | null
  watchlist: string | null
  escalation: boolean
  cooldown_seconds: number
}
