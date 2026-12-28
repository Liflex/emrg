import {useCallback, useEffect, useId, useRef, useState} from 'react'
import {featureLogLabels} from '../lib/featureLogI18n'
import {useI18n, type Locale} from '../lib/i18n'
import './FeatureLog.css'

type Props = {
  generation: number
  active: boolean
  disabled: boolean
  send: (op: string, payload: Record<string, unknown>) => Promise<any>
}

const statuses = ['pending', 'shipped', 'reverted', 'skipped'] as const
const origins = ['fork', 'upstream', 'unknown'] as const
const areas = ['core', 'module', 'mixed', 'unknown'] as const
type Status = typeof statuses[number]
type Entry = {
  id: string
  status: Status
  origin: typeof origins[number]
  area: typeof areas[number]
  revision: string | null
  draft_revision?: string
  shortlisted: boolean
}
type CatalogEntry = Entry & {text: Record<Locale, {title: string; summary: string; verify: string}>}
type LocalEntry = Entry & {
  summary: string | null
  initiative: boolean
  redacted: boolean
  history: {status: 'shipped' | 'reverted'; at: string; target_revision?: string | null}[]
  upstream?: {
    decision: keyof Labels['upstreamDecision']
    at: string
    start: string | null
    tip: string | null
    active: boolean
  }
}
type Snapshot = {catalog_version: number | null; catalog: CatalogEntry[]; local: LocalEntry[]}
type Labels = typeof featureLogLabels.en
type Action = {action: 'list'}
  | {action: 'shortlist'; id: string; selected: boolean}
  | {action: 'draft'; id: string; lang: Locale; expected_revision: string}

export function FeatureLog({generation, active, disabled, send}: Props) {
  const {lang} = useI18n()
  const locale = lang === 'ru' || lang === 'zh' ? lang : 'en'
  const labels = featureLogLabels[locale]
  const id = useId()
  return <section className="liflex-feature-log" aria-labelledby={id} hidden={!active}>
    <h2 id={id}>{labels.name}</h2>
    {active && disabled && <p role="status">{labels.busy}</p>}
    <Journal key={generation} generation={generation} send={send} lang={locale} labels={labels}
      active={active && !disabled}/>
  </section>
}

function Journal({generation, send, lang, labels, active}: Pick<Props, 'generation' | 'send' | 'active'> & {
  lang: Locale
  labels: Labels
}) {
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [busy, setBusy] = useState(true)
  const [problem, setProblem] = useState<'staleDraft' | 'unavailable'>()
  const [status, setStatus] = useState<Status | 'all'>('all')
  const [origin, setOrigin] = useState<Entry['origin'] | 'all'>('all')
  const [area, setArea] = useState<Entry['area'] | 'all'>('all')
  const [shortlistOnly, setShortlistOnly] = useState(false)
  const [draft, setDraft] = useState<{text: string; lang: Locale}>()
  const [notice, setNotice] = useState<'copied' | 'copyFailed'>()
  const request = useRef(0)
  const started = useRef(false)
  const preview = useRef<HTMLTextAreaElement>(null)
  const draftButton = useRef<HTMLButtonElement>(null)
  const refreshButton = useRef<HTMLButtonElement>(null)
  const visibleDraft = draft?.lang === lang ? draft : undefined

  const run = useCallback(async (action: Action) => {
    const current = ++request.current
    setBusy(true)
    setProblem(undefined)
    setDraft(undefined)
    setNotice(undefined)
    try {
      const reply = await send('feature_log', {...action, generation})
      if (current !== request.current) return
      if (action.action === 'draft' && reply?.status === 'stale') {
        setSnapshot(undefined)
        setProblem('staleDraft')
        return
      }
      if (reply?.status !== 'ok') throw new Error('Journal operation unavailable')
      if (action.action === 'draft') {
        if (typeof reply.draft !== 'string' || reply.draft_revision !== action.expected_revision) {
          throw new Error('Journal draft unavailable')
        }
        setDraft({text: reply.draft, lang: action.lang})
      } else {
        if (!Array.isArray(reply.catalog) || !Array.isArray(reply.local)) {
          throw new Error('Journal snapshot unavailable')
        }
        setSnapshot(reply)
      }
    } catch {
      if (current !== request.current) return
      setSnapshot(undefined)
      setProblem('unavailable')
    } finally {
      if (current === request.current) setBusy(false)
    }
  }, [generation, send])

  useEffect(() => {
    if (!active || started.current) return
    started.current = true
    void run({action: 'list'})
  }, [active, run])
  useEffect(() => { if (active && visibleDraft) preview.current?.focus() }, [active, visibleDraft])

  async function copyDraft() {
    if (!visibleDraft) return
    try {
      await navigator.clipboard.writeText(visibleDraft.text)
      setNotice('copied')
    } catch {
      preview.current?.focus()
      preview.current?.select()
      setNotice('copyFailed')
    }
  }

  function matches(entry: Entry) {
    return (status === 'all' || status === entry.status)
      && (origin === 'all' || origin === entry.origin)
      && (area === 'all' || area === entry.area)
      && (!shortlistOnly || entry.status !== 'skipped' && entry.shortlisted)
  }

  function card(entry: CatalogEntry | LocalEntry) {
    return <JournalEntry key={entry.id} entry={entry} lang={lang} labels={labels} busy={busy}
      shortlist={() => void run({action: 'shortlist', id: entry.id, selected: !entry.shortlisted})}
      openDraft={button => {
        if (!entry.draft_revision) return
        draftButton.current = button
        void run({action: 'draft', id: entry.id, lang, expected_revision: entry.draft_revision})
      }}/>
  }

  const catalog = snapshot?.catalog.filter(matches) ?? []
  const local = snapshot?.local.filter(matches) ?? []
  if (!active) return null
  return <>
    <div className="feature-log-toolbar">
      <label>{labels.statusLabel}
        <select value={status} onChange={event => setStatus(event.target.value as typeof status)}>
          <option value="all">{labels.all}</option>
          {statuses.map(value => <option key={value} value={value}>{labels[value]}</option>)}
        </select>
      </label>
      <label>{labels.originLabel}
        <select value={origin} onChange={event => setOrigin(event.target.value as typeof origin)}>
          <option value="all">{labels.all}</option>
          {origins.map(value => <option key={value} value={value}>{labels[value]}</option>)}
        </select>
      </label>
      <label>{labels.areaLabel}
        <select value={area} onChange={event => setArea(event.target.value as typeof area)}>
          <option value="all">{labels.all}</option>
          {areas.map(value => <option key={value} value={value}>{labels[value]}</option>)}
        </select>
      </label>
      <label className="feature-log-checkbox">
        <input type="checkbox" checked={shortlistOnly} onChange={event => setShortlistOnly(event.target.checked)}/>
        {labels.shortlistOnly}
      </label>
      <button ref={refreshButton} type="button" disabled={busy} onClick={() => void run({action: 'list'})}>{labels.refresh}</button>
    </div>
    {busy && <p role="status">{labels.loading}</p>}
    {problem && <p role="alert">{labels[problem]}</p>}
    {snapshot?.catalog_version === null && <p>{labels.catalogUnavailable}</p>}
    {visibleDraft && <div className="feature-log-preview">
      <label>{labels.preview}
        <textarea readOnly value={visibleDraft.text} ref={preview}/>
      </label>
      <div className="feature-log-actions">
        <button type="button" onClick={() => void copyDraft()}>{labels.copy}</button>
        <button type="button" onClick={() => {
          setDraft(undefined)
          setNotice(undefined)
          const button = draftButton.current?.isConnected ? draftButton.current : refreshButton.current
          button?.focus()
        }}>{labels.close}</button>
      </div>
      {notice && <p role="status">{labels[notice]}</p>}
    </div>}
    {snapshot && !catalog.length && !local.length && <p>{labels.empty}</p>}
    {catalog.length > 0 && <section>
      <h3>{labels.catalog}</h3>
      <div className="feature-log-entries">{catalog.map(card)}</div>
    </section>}
    {local.length > 0 && <section>
      <h3>{labels.local}</h3>
      <p>{labels.localHelp}</p>
      {statuses.map(group => {
        const entries = local.filter(entry => entry.status === group)
        if (!entries.length) return null
        return <section key={group}>
          <h4>{labels[`${group}Group`]}</h4>
          <div className="feature-log-entries">{entries.map(card)}</div>
        </section>
      })}
    </section>}
  </>
}

function JournalEntry({entry, lang, labels, busy, shortlist, openDraft}: {
  entry: CatalogEntry | LocalEntry
  lang: Locale
  labels: Labels
  busy: boolean
  shortlist: () => void
  openDraft: (button: HTMLButtonElement) => void
}) {
  const id = useId()
  const local = 'text' in entry ? undefined : entry
  const text = 'text' in entry ? entry.text[lang] : undefined
  const upstream = local?.upstream
  const title = upstream ? labels.upstreamUpdate : text?.title ?? local?.summary?.trim()
    ?? (local?.redacted ? labels.redacted : labels.unnamed)
  const Heading = local ? 'h5' : 'h4'
  const verify = {pending: labels.verifyPending, shipped: labels.verifyShipped, reverted: labels.verifyReverted}
  return <article aria-labelledby={id}>
    <Heading id={id}>{title || labels.unnamed}</Heading>
    <div className="feature-log-metadata">
      <span>{labels[entry.origin]}</span>
      <span>{labels[entry.area]}</span>
      {local?.initiative && <span>{labels.initiative}</span>}
      {upstream?.active && <strong>{labels.activeRevision}</strong>}
      {!upstream && entry.revision && <span>{labels.revision} <code>{entry.revision}</code></span>}
    </div>
    {upstream && <dl className="feature-log-upstream">
      <dt>{labels.upstreamRange}</dt>
      <dd>{upstream.start ? <code>{upstream.start}</code> : labels.unknown}
        {' → '}{upstream.tip ? <code>{upstream.tip}</code> : labels.unknown}</dd>
      <dt>{labels.decision}</dt>
      <dd>{labels.upstreamDecision[upstream.decision]} · <EventTime at={upstream.at} lang={lang} seconds/></dd>
      {upstream.decision === 'applied' && <>
        <dt>{labels.localMerge}</dt>
        <dd>{entry.revision ? <code>{entry.revision}</code> : labels.unknown}</dd>
      </>}
    </dl>}
    {text && <p>{text.summary}</p>}
    {entry.status !== 'skipped' && <p><strong>{labels.verify}</strong> · {text?.verify ?? verify[entry.status]}</p>}
    {!!local?.history.length && <details>
      <summary>{labels.history}</summary>
      <ol aria-label={labels.history}>
        {local.history.map(({status, at, target_revision}, index) => <li key={index}>
          {labels[status]} · <EventTime at={at} lang={lang} seconds={!!upstream}/>
          {target_revision && <> · {labels.restoredRevision} <code>{target_revision}</code></>}
        </li>)}
      </ol>
    </details>}
    {entry.status !== 'skipped' && <div className="feature-log-actions">
      <button type="button" disabled={busy} aria-pressed={entry.shortlisted} onClick={shortlist}>
        {labels.shortlist}
      </button>
      <button type="button" disabled={busy} onClick={event => openDraft(event.currentTarget)}>{labels.draft}</button>
    </div>}
  </article>
}

function EventTime({at, lang, seconds}: {at: string; lang: Locale; seconds: boolean}) {
  const dateTime = at.replace(' ', 'T') + 'Z'
  return <time dateTime={dateTime}>
    {new Date(dateTime).toLocaleString(lang, {dateStyle: 'medium', timeStyle: seconds ? 'medium' : 'short'})}
  </time>
}
