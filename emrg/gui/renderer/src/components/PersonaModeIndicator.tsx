import {useContext, useEffect, useState, useSyncExternalStore} from 'react'
import {personaRequest} from '../lib/forkProtocol'
import {useI18n} from '../lib/i18n'
import {personaModeLabels} from '../lib/personaModeLabels'
import {DaemonBridgeContext} from './DaemonBridgeProvider'
import './PersonaModeIndicator.css'

const pollMs = 5000
const staleMs = 7500
const noSubscription = () => () => {}

type Props = {sid: string | null; queued: boolean}
type Mode =
  | {kind: 'inactive' | 'uncertain'}
  | {kind: 'active'; scope: 'installation' | 'project'; provider: string; model: string}
const uncertain: Mode = {kind: 'uncertain'}

function readMode(reply: unknown): Mode {
  if (!reply || typeof reply !== 'object') return uncertain
  const {status, active, scope, recipient} = reply as Record<string, unknown>
  if (status !== 'ok') return uncertain
  if (active === false) return {kind: 'inactive'}
  if (active !== true || (scope !== 'installation' && scope !== 'project') ||
      !recipient || typeof recipient !== 'object') return uncertain
  const {provider, model} = recipient as Record<string, unknown>
  if (typeof provider !== 'string' || typeof model !== 'string' || !provider || !model) return uncertain
  return {kind: 'active', scope, provider, model}
}

export function PersonaModeIndicator({sid, queued}: Props) {
  const store = useContext(DaemonBridgeContext)?.bridge.store
  const connected = useSyncExternalStore(store?.subscribe ?? noSubscription, () => {
    const state = store?.get()
    return !state || (state.connected && (!sid || !state.disconnectedBySid[sid]))
  })

  return connected
    ? <LiveIndicator key={sid} sid={sid} queued={queued}/>
    : <Indicator mode={uncertain} queued={queued}/>
}

function LiveIndicator({sid, queued}: Props) {
  const [mode, setMode] = useState<Mode>(uncertain)

  useEffect(() => {
    let disposed = false
    let pending = false
    let version = 0
    let expiry: ReturnType<typeof setTimeout> | undefined

    async function refresh() {
      if (pending) return
      pending = true
      const requestVersion = version
      try {
        const reply = await personaRequest({action: 'status', view: 'composer', sid})
        if (disposed || requestVersion !== version) return
        setMode(readMode(reply))
        clearTimeout(expiry)
        expiry = setTimeout(() => setMode(uncertain), staleMs)
      } catch {
        if (!disposed && requestVersion === version) setMode(uncertain)
      } finally {
        pending = false
        if (!disposed && requestVersion !== version) void refresh()
      }
    }

    function invalidate() {
      version++
      clearTimeout(expiry)
      setMode(uncertain)
      void refresh()
    }
    function onClose(event: Event) {
      if (event.target instanceof HTMLDialogElement && event.target.matches('.liflex-panel')) invalidate()
    }

    void refresh()
    const poll = setInterval(refresh, pollMs)
    window.addEventListener('liflex-models-changed', invalidate)
    window.addEventListener('focus', invalidate)
    window.addEventListener('close', onClose, true)
    return () => {
      disposed = true
      clearTimeout(expiry)
      clearInterval(poll)
      window.removeEventListener('liflex-models-changed', invalidate)
      window.removeEventListener('focus', invalidate)
      window.removeEventListener('close', onClose, true)
    }
  }, [sid])

  return <Indicator mode={mode} queued={queued}/>
}

function Indicator({mode, queued}: {mode: Mode; queued: boolean}) {
  const {lang} = useI18n()
  const labels = personaModeLabels(lang)
  return <div className="persona-mode-indicator" data-mode={mode.kind}>
    <button type="button" aria-label={labels.openSettings}
      onClick={() => window.dispatchEvent(new Event('liflex-persona'))}>{labels.settings}</button>
    <div className="persona-mode-details" role="status">
      <strong>{labels[mode.kind]}</strong>
      {mode.kind === 'active' && <>
        <span className="persona-mode-recipient">
          {labels[mode.scope]}{' · '}<bdi>{mode.provider} / {mode.model}</bdi>
        </span>
        <div>{labels.limits}</div>
      </>}
      {queued ? <div>{labels.queue}</div> : mode.kind === 'uncertain' && <div>{labels.check}</div>}
    </div>
  </div>
}
