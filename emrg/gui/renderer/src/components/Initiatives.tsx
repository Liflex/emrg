import {useEffect, useRef, useState} from 'react'
import {useI18n} from '../lib/i18n'
import {useWindowPart} from '../lib/windowHandoff'
import type {Data, Note, Reply} from '../lib/forkProtocol'

type Props = {
  sid: string | null
  active?: boolean
  send: (op: string, payload: Data, rid: string) => Promise<Reply>
  onChat: (id: string, message?: string) => void
}

export function Initiatives({sid, active=true, send, onChat}: Props) {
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

  return <section className="liflex-notes" aria-label={label('title')}>
    <div className="line">
      {sid?<select aria-label={label('title')} disabled={busy||!!draft||!!addition} value={general?'main':'project'}
        onChange={e=>{setGeneral(e.target.value==='main');setRows(undefined);setLost([]);select(undefined);receipt(undefined)}}>
        <option value="project">{label('project')}</option>
        <option value="main">{label('untitled')}</option>
      </select>:<h2>{label('untitled')}</h2>}
      <button disabled={busy} onClick={()=>{fail('');confirm('');void load()}}>{label('refresh')}</button>
    </div>
    <p>{label('local')}</p>
    <form onSubmit={e=>{e.preventDefault();if(draft.trim())void change('add')}}>
      <label>{label('new')}
        <textarea value={draft} maxLength={2000} placeholder={label('limit')} disabled={busy}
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
}
