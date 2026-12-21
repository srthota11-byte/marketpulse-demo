import { useState } from 'react'
import { BellRing, Settings2 } from 'lucide-react'
import type { AlertRule, Watchlists } from './api'
import { call, url, useResource } from './api'
import { Panel, ResourceState } from './components'
import { detectorCategories } from './discovery'
import { human } from './format'

export const browserPreference = 'marketpulse-browser-alerts'

const numeric = [
  ['min_score', 'Minimum score', 100, 'any'],
  ['min_relative_volume', 'Minimum relative volume (×)', 10000, 'any'],
  ['min_dollar_volume', 'Minimum dollar volume ($)', 1e12, 'any'],
  ['cooldown_seconds', 'Cooldown (seconds)', 86400, '1'],
] as const

function browserState() {
  return (
    typeof Notification !== 'undefined' &&
    Notification.permission === 'granted' &&
    window.localStorage.getItem(browserPreference) === 'enabled'
  )
}

function RuleEditor({ rule, lists }: { rule: AlertRule; lists: Watchlists | null }) {
  const [form, setForm] = useState(rule)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [failed, setFailed] = useState(false)
  const [browserEnabled, setBrowserEnabled] = useState(browserState)
  const [browserMessage, setBrowserMessage] = useState('')
  const supported = typeof Notification !== 'undefined' && window.isSecureContext

  async function save(event: React.FormEvent) {
    event.preventDefault()
    setPending(true)
    setMessage('')
    setFailed(false)
    try {
      const stored = await call<AlertRule>(url('notifications/rule'), {
        method: 'PUT',
        body: JSON.stringify(form),
      })
      setForm(stored)
      setMessage('Alert rule saved.')
    } catch (error) {
      setFailed(true)
      setMessage(error instanceof Error ? error.message : 'Unable to save the rule.')
    } finally {
      setPending(false)
    }
  }

  async function browserOptIn() {
    try {
      const decision = await Notification.requestPermission()
      if (decision === 'granted') {
        window.localStorage.setItem(browserPreference, 'enabled')
        setBrowserEnabled(true)
        setBrowserMessage('Browser notifications enabled for this local terminal.')
      } else {
        setBrowserMessage('Browser notifications remain off. The in-app inbox is available.')
      }
    } catch {
      setBrowserMessage('This browser did not grant notifications. The in-app inbox remains available.')
    }
  }

  return (
    <>
      <form
        className="editor alert-editor"
        aria-label="Operational alert rule"
        onSubmit={(event) => {
          void save(event)
        }}
      >
        <div className="alert-editor-head">
          <label className="checkbox">
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(event) => setForm({ ...form, enabled: event.target.checked })}
            />{' '}
            Apply custom alert rule
          </label>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={form.escalation}
              onChange={(event) => setForm({ ...form, escalation: event.target.checked })}
            />{' '}
            Allow severity escalations
          </label>
        </div>
        <div className="alert-fields">
          {numeric.map(([field, label, max, step]) => (
            <label key={field}>
              {label}
              <input
                type="number"
                min={0}
                max={max}
                step={step}
                value={form[field]}
                onChange={(event) => setForm({ ...form, [field]: Number(event.target.value) })}
              />
            </label>
          ))}
          <label>
            Minimum absolute bar move (%)
            <input
              type="number"
              min={0}
              max={1000}
              step="any"
              value={+(form.min_abs_return * 100).toFixed(8)}
              onChange={(event) => setForm({ ...form, min_abs_return: Number(event.target.value) / 100 })}
            />
          </label>
          <label>
            Anomaly category
            <select
              value={form.category ?? ''}
              onChange={(event) => setForm({ ...form, category: event.target.value || null })}
            >
              <option value="">All categories</option>
              {detectorCategories.map((category) => (
                <option value={category} key={category}>
                  {human(category)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Watchlist membership
            <select
              value={form.watchlist ?? ''}
              onChange={(event) => setForm({ ...form, watchlist: event.target.value || null })}
            >
              <option value="">All watched symbols</option>
              {form.watchlist && !lists?.items.some((list) => list.name === form.watchlist) && (
                <option value={form.watchlist}>{form.watchlist} (unavailable)</option>
              )}
              {lists?.items.map((list) => (
                <option key={list.name}>{list.name}</option>
              ))}
            </select>
          </label>
        </div>
        <div className="form-buttons">
          <button className="primary" disabled={pending} aria-busy={pending}>
            Save alert rule
          </button>
          {message && (
            <span className={failed ? 'warning' : 'muted'} role={failed ? 'alert' : 'status'}>
              {message}
            </span>
          )}
        </div>
        <p className="muted">
          This rule applies to new operational alerts. At zero, a threshold leaves that condition open.
          Default inbox controls still apply when the custom rule is off.
        </p>
      </form>
      <div className="panel-foot browser-alerts">
        <span>
          <BellRing size={15} /> Browser notifications: {browserEnabled ? 'On' : 'Off'}
        </span>
        {supported ? (
          browserEnabled ? (
            <button
              type="button"
              onClick={() => {
                window.localStorage.removeItem(browserPreference)
                setBrowserEnabled(false)
                setBrowserMessage('Browser notifications turned off.')
              }}
            >
              Turn off
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                void browserOptIn()
              }}
            >
              Enable browser notifications
            </button>
          )
        ) : (
          <span>Unavailable in this browser.</span>
        )}
        {browserMessage && <span role="status">{browserMessage}</span>}
      </div>
    </>
  )
}

export function AlertRulePanel({ lists }: { lists: Watchlists | null }) {
  const rule = useResource<AlertRule>(url('notifications/rule'))
  return (
    <Panel
      title="Alert configuration"
      className="alert-configuration"
      action={<Settings2 className="muted" size={16} aria-hidden="true" />}
    >
      <ResourceState resource={rule}>{(data) => <RuleEditor rule={data} lists={lists} />}</ResourceState>
    </Panel>
  )
}
