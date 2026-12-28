import {useEffect, useId, useRef, useState, type Ref} from 'react'
import {useI18n} from '../lib/i18n'
import {useWindowPart} from '../lib/windowHandoff'
import {initiativeDirections, initiativeModes} from '../lib/forkProtocol'
import type {Data, InitiativeMode, InitiativeStatus, Note, Reply} from '../lib/forkProtocol'

type Props = {
  sid: string | null
  active?: boolean
  initiative?: InitiativeStatus
  operate?: (payload: Data) => Promise<Reply>
  generation?: number
  disconnected?: boolean
  draining?: boolean
  send: (op: string, payload: Data, rid: string) => Promise<Reply>
  onChat: (id: string, message?: string) => void
}

export function Initiatives({sid, active=true, send, onChat, initiative, operate, generation, disconnected, draining}: Props) {
  const {t} = useI18n()
  const [general, setGeneral] = useState(false)
  const scope = general ? null : sid
  const [lost, setLost] = useState<number[]>([])
  const [rows, setRows] = useState<Note[]>()
  const [selected, select] = useState<number>()
  const [draft, setDraft] = useState('')
  const [addition, setAddition] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const [saved, receipt] = useState<number>()
  const [removing, confirm] = useState('')
  const seq = useRef(0)
  const noteInput = useRef<HTMLTextAreaElement>(null)
  const diagnostics = useRef<HTMLElement>(null)
  const retry = useRef(new Map<string,{version?:number;rid:string}>())
  const note = rows?.find(n=>n.id===selected)
  const key = note && note.id + ':' + note.version
  const label = (name:string) => t('notes.'+name)
  useWindowPart('notes',()=> busy || draft || addition ? undefined : {})

  async function load() {
    const n=++seq.current
    try {
      const r=await send('notes',{action:'list',sid:scope},crypto.randomUUID())
      if(n!==seq.current)return
      if(r.status!=='ok'||!r.notes) {
        setRows(undefined)
        fail(label('unavailable'))
        return
      }
      setLost(r.missing??[])
      setRows([...r.notes].sort((a,b)=>
        Number(b.state==='prioritized')-Number(a.state==='prioritized') || b.id-a.id))
    } catch {
      if(n===seq.current)fail(label('error'))
    }
  }

  useEffect(()=>{
    if(active) {
      fail('')
      confirm('')
      void load()
    }
    return ()=>{seq.current++}
  },[active,scope])

  async function change(action:string) {
    if(busy)return
    const text=action==='add'?draft.trim():action==='append'?addition.trim():undefined
    const target=action==='add'?{}:{id:note?.id,version:note?.version}
    ++seq.current
    setBusy(true)
    fail('')
    confirm('')
    receipt(undefined)
    try {
      const payload={sid:scope,action,...target,text}
      // An explicit retry keeps the original revision, even after a list refresh.
      const fingerprint=JSON.stringify([scope,action,target.id,text])
      const attempt=retry.current.get(fingerprint)??{rid:crypto.randomUUID(),version:target.version}
      retry.current.set(fingerprint,attempt)
      const result=await send('notes',{...payload,version:attempt.version},attempt.rid)
      if(['ok','invalid','stale','conflict','missing'].includes(result.status))retry.current.delete(fingerprint)
      if(result.status==='ok') {
        if(action==='add'){
          setDraft('')
          select(result.note?.id)
          receipt(result.note?.id)
        } else {
          setAddition('')
          if(action==='delete')select(undefined)
        }
      } else fail(label(result.status==='stale'?'stale':'error'))
      await load()
    } catch {fail(label('error'))}
    finally {setBusy(false)}
  }

  return <>
    {(initiative||operate)&&<div className="line">
      <button type="button" disabled={busy} onClick={()=>focusJump(noteInput.current)}>{label('jumpToNotes')}</button>
      {initiative&&<button type="button" onClick={()=>{
        const summary=diagnostics.current
        if(summary?.parentElement instanceof HTMLDetailsElement)summary.parentElement.open=true
        focusJump(summary)
      }}>{label('jumpToDiagnostics')}</button>}
    </div>}
    {(initiative||operate)&&<InitiativeControls status={initiative} generation={generation}
      disconnected={disconnected} draining={draining} diagnostics={diagnostics}
      operate={operate??(payload=>send('initiative',payload,crypto.randomUUID()))}/>}
    <section className="liflex-notes" aria-label={label('title')}>
    <div className="line">
      {sid?<select aria-label={label('title')} disabled={busy||!!draft||!!addition} value={general?'main':'project'}
        onChange={e=>{setGeneral(e.target.value==='main');setRows(undefined);setLost([]);select(undefined);receipt(undefined)}}>
        <option value="project">{label('project')}</option>
        <option value="main">{label('untitled')}</option>
      </select>:<h2>{label('untitled')}</h2>}
      <button disabled={busy} onClick={()=>{fail('');confirm('');void load()}}>{label('refresh')}</button>
    </div>
    <p>{label('local')}</p>
    <p>{label('entryHelp')}</p>
    <form onSubmit={e=>{e.preventDefault();if(draft.trim())void change('add')}}>
      <label>{label('new')}
        <textarea ref={noteInput} value={draft} maxLength={2000} placeholder={label('limit')} disabled={busy}
          onChange={e=>setDraft(e.target.value)}/>
      </label>
      <button className="primary" disabled={busy||!!addition||!draft.trim()||!rows}>{label('add')}</button>
      {saved&&<span role="status" className="pass">{t('notes.saved',{id:saved})}</span>}
    </form>
    {error&&<p role="alert" className="fail">{error}</p>}
    {!rows&&!error&&<p role="status">{label('loading')}</p>}
    {lost.length>0&&<p role="alert" className="fail">{label('missing')} · {lost.map(id=>'№'+id).join(', ')}</p>}
    {rows?.length===0&&!lost.length&&<p className="empty">{label('empty')}</p>}
    {!!rows?.length&&<div className="changes">
      <div className="queue">
        {rows.map(n=><button type="button" key={n.id} aria-pressed={n.id===selected}
          disabled={busy||!!addition} onClick={()=>{confirm('');select(n.id);receipt(undefined)}}>
          <small>№{n.id} · {label(n.state)}</small>
          {n.text.slice(0,90)}{n.text.length>90?'…':''}
        </button>)}
      </div>
      {note&&<article>
        <div className="line">
          <strong>{label(note.source)}</strong>
          {note.sid&&<button disabled={busy||!!addition||!!draft} onClick={()=>onChat(note.sid!,note.message)}>{label('chat')}</button>}
        </div>
        <p className="note-body">{note.text}</p>
        <details><summary>{label('history')}</summary>
          <ol>{note.history?.map((e,i)=><li key={i}>{label(e.action)}</li>)}</ol>
        </details>
        {!['cancelled','forbidden'].includes(note.state)&&<>
          <textarea placeholder={label('append')} aria-label={label('append')} maxLength={2000} disabled={busy}
            value={addition} onChange={e=>setAddition(e.target.value)}/>
          <div className="line">
            <button disabled={busy||!addition.trim()} onClick={()=>change('append')}>{label('append')}</button>
            {['now','defer','forbid','cancel'].map(action=>
              <button disabled={busy||!!addition||(note.state==='clarify'&&['now','defer'].includes(action))} key={action} onClick={()=>change(action)}>{label(action)}</button>)}
          </div>
        </>}
        {removing===key?<div className="line">
          <button disabled={busy} onClick={()=>change('delete')}>{label('confirm')}</button>
          <button onClick={()=>confirm('')}>{label('back')}</button>
        </div>:<button disabled={busy||!!addition} onClick={()=>confirm(key!)}>{label('delete')}</button>}
      </article>}
    </div>}
    </section>
  </>
}

function focusJump(target: HTMLElement | null) {
  target?.focus({preventScroll:true})
  target?.scrollIntoView?.({block:'center'})
}

const reasons = new Set(['off','local','stopped','authority_stopped','unavailable','direction','route',
  'profile','chat','budget','unbounded','review','reconcile','sources','expired','crash','crashes','clock','waiting'])
const initiativeErrors = new Set(['needs_model','invalid','unavailable','stale','reopen','offline','reconnecting','busy'])

function InitiativeControls({status,generation,disconnected,draining,operate,diagnostics}:{
  status?:InitiativeStatus; generation?:number; disconnected?:boolean; draining?:boolean
  operate:(payload:Data)=>Promise<Reply>
  diagnostics:Ref<HTMLElement>
}) {
  const {t}=useI18n()
  const heading=useId()
  const [busy,setBusy]=useState(false)
  const [notice,setNotice]=useState('')
  const [unconfirmed,setUnconfirmed]=useState(false)
  const message=(key:string,params?:Data)=>t('initiative.'+key,params)
  async function submit(payload:Data) {
    if(busy||disconnected)return
    setBusy(true)
    setNotice('')
    try {
      const {status:reply}=await operate(payload)
      if(reply==='ok'){
        setUnconfirmed(false)
        if(payload.action!=='status')setNotice('saved')
      }else{
        if(['stale','reopen','offline','reconnecting'].includes(reply))setUnconfirmed(true)
        setNotice('error.'+(initiativeErrors.has(reply)?reply:'failed'))
      }
    }catch{
      setUnconfirmed(true)
      setNotice('error.offline')
    }finally{setBusy(false)}
  }
  const unavailable=busy||disconnected||status?.reason==='unavailable'
  const locked=unavailable||unconfirmed||draining
  const configKey=JSON.stringify([generation,status?.mode,status?.directions,status?.routes,
    status?.available,status?.route_snapshot,status?.routes_confirmed])
  const reason=status?.reason
  return <section className="liflex-initiative" aria-labelledby={heading}>
    <h2 id={heading}>{message('title')}</h2>
    {!status ? <p>{message('reason.unavailable')}</p> : <>
      <p>{message('policy')}</p>
      <div className="initiative-summary">
        <p role="status">{message('reason.'+(reason&&reasons.has(reason)?reason:
          reason?'waiting':status.jobs.running?'running':'idle'))}</p>
        <p>{message('currentMode',{mode:message('mode.'+status.mode)})}</p>
        <p>{message('background',{model:status.background||message('none')})}</p>
        <p>{message('calls',{used:status.calls,limit:status.limits.calls??'—'})}</p>
        <p>{message('tokens',{used:status.tokens,limit:status.limits.tokens??'—'})}</p>
      </div>
      <details>
        <summary ref={status.observations.length ? undefined : diagnostics}>{message('limits')}</summary>
        <ul>{(['idle_seconds','interval_seconds','variant_seconds','variants','candidates'] as const).map(key=>
          status.limits[key]!==undefined&&<li key={key}>{message('limit.'+key,{value:status.limits[key]})}</li>)}
          <li>{message('single')}</li>
        </ul>
        <p>{message('jobs',{queued:status.jobs.queued??0,running:status.jobs.running??0,
          waiting:status.jobs.waiting??0,finished:status.jobs.finished??0})}</p>
      </details>
      <InitiativeSettings key={configKey} status={status} locked={!!locked} submit={submit}/>
      {!!status.observations.length&&<details>
        <summary ref={diagnostics}>{message('observations',{count:status.observations.length})}</summary>
        <p>{message('retention')}</p>
        <p>{message('selfCheckHelp')}</p>
        <ul className="initiative-observations">{status.observations.map(row=><li key={row.id}>
          <strong>{[row.component,row.operation,row.outcome,row.version].map(value=>{
            const key='initiative.event.'+value
            const translated=t(key)
            return translated===key?value:translated
          }).join(' · ')}</strong>
          <div>{message('counts',{episodes:row.episodes,repeats:row.repeats,operations:row.operations})}</div>
          {row.gap&&<small className="fail">{message('gap')}</small>}
        </li>)}</ul>
      </details>}
    </>}
    <div className="line initiative-buttons">
      {status&&status.mode!=='off'&&<button type="button" disabled={unavailable||reason==='stopped'||reason==='authority_stopped'}
        onClick={()=>void submit({action:'stop'})}>{message('stop')}</button>}
      {status&&<button type="button" disabled={locked||!['stopped','crashes','clock'].includes(reason??'')}
        onClick={()=>void submit({action:'resume'})}>{message('resume')}</button>}
      {status&&status.mode!=='off'&&<button type="button" disabled={locked}
        onClick={()=>void submit({action:'configure',mode:'off',directions:[],routes:[]})}>{message('disable')}</button>}
      <button type="button" disabled={busy||disconnected}
        onClick={()=>void submit({action:'status'})}>{message('refresh')}</button>
    </div>
    {notice&&<p role={notice==='saved'?'status':'alert'} className={notice==='saved'?'pass':'fail'}>{message(notice)}</p>}
  </section>
}

function InitiativeSettings({status,locked,submit}:{
  status:InitiativeStatus; locked:boolean; submit:(payload:Data)=>Promise<void>
}) {
  const {t}=useI18n()
  const [mode,setMode]=useState(status.mode)
  const [directions,setDirections]=useState(status.directions)
  const [routes,setRoutes]=useState(status.routes_confirmed===false?[]:status.routes)
  const selectedRoutes=status.available.filter(route=>routes.includes(route))
  const allowed=mode!=='auto'||(!!status.route_snapshot&&!!status.background&&!!directions.length&&!!selectedRoutes.length)
  const pendingMode=mode!==status.mode
  return <form className="initiative-settings" onSubmit={event=>{
    event.preventDefault()
    if(locked||!allowed)return
    void submit({action:'configure',mode,directions:mode==='auto'?directions:[],
      routes:mode==='auto'?selectedRoutes:[],...(mode==='auto'?{route_snapshot:status.route_snapshot}:{})})
  }}>
    <label>{t('initiative.mode')}
      <select value={mode} disabled={locked} onChange={event=>setMode(event.target.value as InitiativeMode)}>
        {initiativeModes.map(value=><option key={value} value={value}>{t('initiative.mode.'+value)}</option>)}
      </select>
    </label>
    {mode==='auto'&&<div className="initiative-choices">
      <fieldset disabled={locked}>
        <legend>{t('initiative.directions')}</legend>
        {initiativeDirections.map(direction=><label key={direction}>
          <input type="checkbox" checked={directions.includes(direction)} onChange={event=>
            setDirections(event.target.checked?[...directions,direction]:directions.filter(value=>value!==direction))}/>
          {t('initiative.direction.'+direction)}
        </label>)}
      </fieldset>
      <fieldset disabled={locked}>
        <legend>{t('initiative.routes')}</legend>
        {!status.available.length&&<p>{t('initiative.error.needs_model')}</p>}
        {status.available.map(route=><label key={route}>
          <input type="checkbox" checked={routes.includes(route)} onChange={event=>
            setRoutes(event.target.checked?[...routes,route]:routes.filter(value=>value!==route))}/>
          {route}
        </label>)}
        {!!status.routes.length&&(status.routes_confirmed===false||
          status.routes.some(route=>!status.available.includes(route)))&&<p className="fail">{t('initiative.revoked')}</p>}
      </fieldset>
    </div>}
    <button className="primary" disabled={locked||!allowed||(!pendingMode&&mode!=='auto')}>
      {t('initiative.save')}
    </button>
  </form>
}
