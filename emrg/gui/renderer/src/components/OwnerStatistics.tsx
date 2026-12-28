import {useEffect, useMemo, useRef, useState} from 'react'
import type {UsageWindowReading} from '../lib/daemonBridge'
import {useI18n} from '../lib/i18n'
import {USAGE_SEGMENTS, type UsageGroup} from '../lib/usageRanking'
import './OwnerStatistics.css'

export type StatisticsSource = {
  reading: UsageWindowReading | null
  connected: boolean
  nameOf: (sid: string) => string | undefined
  canOpen: (sid: string) => boolean
  openSession: (sid: string) => Promise<boolean>
}

const jobKinds = new Set([
  'upstream', 'upstream_review', 'codex_check', 'chat', 'terminal', 'cycle', 'recheck',
  'revise', 'condition', 'compact', 'save_image', 'save_attachment', 'write_file', 'improve', 'initiative',
])

function compareInput(a: UsageGroup, b: UsageGroup) {
  return (b.input ?? -1) - (a.input ?? -1)
    || (b.output ?? -1) - (a.output ?? -1)
    || (a.session ?? '').localeCompare(b.session ?? '')
}

export function OwnerStatistics({source, sid, jobs, blocked, controllerUnavailable, onOpened}: {
  source: StatisticsSource
  sid: string | null
  jobs: readonly string[] | undefined
  blocked: boolean
  controllerUnavailable: boolean
  onOpened: () => void
}) {
  const {t, lang} = useI18n()
  const {reading, connected, nameOf, canOpen, openSession} = source
  const count = useMemo(() => new Intl.NumberFormat(lang), [lang])
  const clock = useMemo(() => new Intl.DateTimeFormat(lang, {
    month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
  }), [lang])
  const token = (value: number | null | undefined) => value == null
    ? <abbr title={t('ownerStats.unmeasured')} aria-label={t('ownerStats.unmeasured')}>—</abbr>
    : count.format(value)
  const groups = reading?.groups
  const rows = useMemo(() => (groups ?? []).filter(
    (group): group is UsageGroup & {session: string} => !!group.session,
  ).sort(compareInput), [groups])
  const unnamed = groups?.find(group => group.session === null &&
    (group.calls > 0 || USAGE_SEGMENTS.some(segment => (group[segment] ?? 0) > 0)))
  const current = sid ? groups?.find(group => group.session === sid) : undefined
  const currentUsage = current ?? {input: reading?.sessionInput, cache: reading?.sessionCache, output: reading?.sessionOutput}
  const breakdown = (usage: {input?: number | null; cache?: number | null; output?: number | null} | null) =>
    <dl className="owner-stat-metrics">{USAGE_SEGMENTS.map(segment => <div key={segment}>
      <dt>{t('ownerStats.'+segment)}</dt><dd>{token(usage?.[segment])}</dd>
    </div>)}</dl>
  const from = reading?.windowStart == null ? null : new Date(reading.windowStart * 1000)
  const to = reading?.windowEnd == null ? null : new Date(reading.windowEnd * 1000)
  const hasRange = from && to && Number.isFinite(from.getTime()) && Number.isFinite(to.getTime())
  const [opening, setOpening] = useState<string>()
  const [failed, setFailed] = useState(false)
  const pending = useRef(false)
  const mounted = useRef(false)
  const unavailable = !connected || blocked

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  async function jump(id: string) {
    if (pending.current || unavailable || !canOpen(id)) return
    pending.current = true
    setOpening(id)
    setFailed(false)
    try {
      const success = await openSession(id)
      if (mounted.current) {
        if (success) onOpened()
        else setFailed(true)
      }
    } catch {
      setFailed(true)
    } finally {
      pending.current = false
      setOpening(undefined)
    }
  }

  return <section className="owner-stats" aria-labelledby="owner-stats-title">
    <header>
      <h2 id="owner-stats-title">{t('forkTabs.statistics')}</h2>
      <p>{t('ownerStats.scope')}</p>
      {hasRange && <p className="owner-stat-period">
        <time dateTime={from.toISOString()}>{clock.format(from)}</time>{' — '}
        <time dateTime={to.toISOString()}>{clock.format(to)}</time>
      </p>}
      {!connected
        ? <p role="status">{t(reading ? 'ownerStats.offlineCached' : 'ownerStats.offline')}</p>
        : !reading && <p role="status">{t('ownerStats.noReading')}</p>}
    </header>
    <div className="owner-stat-cards">
      <article aria-labelledby="owner-machine-title">
        <h3 id="owner-machine-title">{t('ownerStats.machine')}</h3>
        {breakdown(reading)}
      </article>
      <article aria-labelledby="owner-chat-title">
        <h3 id="owner-chat-title">{t('ownerStats.current')}</h3>
        {sid ? <>
          <p><bdi>{nameOf(sid)?.trim() || t('ownerStats.untitled')}</bdi></p>
          <small><bdi>{sid}</bdi></small>
          {breakdown(currentUsage)}
        </> : <p>{t('ownerStats.noChat')}</p>}
      </article>
    </div>
    <p>{t('ownerStats.legend')}</p>
    <section className="owner-stat-jobs" aria-labelledby="owner-jobs-title">
      <h3 id="owner-jobs-title">{t('ownerStats.jobs')}</h3>
      {controllerUnavailable || jobs === undefined ? <p>{t('ownerStats.jobsUnavailable')}</p>
        : jobs.length === 0 ? <p>{t('ownerStats.jobsEmpty')}</p>
        : <ul>{jobs.map((kind, index) => <li key={index}>
          {t('ownerStats.job.'+(jobKinds.has(kind) ? kind : 'other'))}
        </li>)}</ul>}
    </section>
    <div>
      <h3 id="owner-usage-title">{t('ownerStats.bySession')}</h3>
      {opening && <p role="status">{t('ownerStats.opening')}</p>}
      {failed && <p role="alert">{t('ownerStats.openFailed')}</p>}
      {rows.length ? <div className="owner-stat-table" role="region" tabIndex={0} aria-labelledby="owner-usage-title">
        <table>
          <thead><tr>
            <th scope="col">{t('usage.col.session')}</th>
            {USAGE_SEGMENTS.map(segment => <th key={segment} scope="col"
              aria-sort={segment==='input'?'descending':undefined}>{t('ownerStats.'+segment)}</th>)}
          </tr></thead>
          <tbody>{rows.map(row => {
            const id = row.session
            const title = nameOf(id)?.trim() || t('ownerStats.untitled')
            return <tr key={id}>
              <th scope="row" aria-current={id === sid ? 'true' : undefined}>
                {!id.startsWith('sub-') && canOpen(id) ? <button type="button" disabled={unavailable || !!opening}
                  aria-label={`${title} · ${id}`}
                  onClick={() => void jump(id)}><bdi>{title}</bdi> · <bdi>{id.slice(-8)}</bdi></button>
                  : <bdi>{title}</bdi>}
                <small><bdi>{id}</bdi></small>
              </th>
              {USAGE_SEGMENTS.map(segment => <td key={segment}>{token(row[segment])}</td>)}
            </tr>
          })}</tbody>
        </table>
      </div> : <p>{t('ownerStats.noRows')}</p>}
      {unnamed && <article className="owner-stat-unassigned" aria-labelledby="owner-unassigned-title">
        <h3 id="owner-unassigned-title">{t('ownerStats.unassigned')}</h3>
        <p>{t('ownerStats.unassignedHelp')}</p>
        {breakdown(unnamed)}
      </article>}
    </div>
  </section>
}
