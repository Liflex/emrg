import {createRoot} from 'react-dom/client'
import {useEffect,useState,useRef} from 'react'
import {ChangesPanel} from './components/ChangesPanel'
import {ProvidersPanel,PickModel} from './components/ProvidersPanel'
import {ModulesPanel} from './components/ModulesPanel'
import {ForkContext} from './lib/forkContext'
import {forkRequest,type Snapshot,type Data} from './lib/forkProtocol'
import './fork.css'

const tabs=['Чаты','Изменения','Провайдеры','Модули']
const signs=['◫','⇄','◎','◇']
function App(){
  const [data,set]=useState<Snapshot>()
  const [tab,go]=useState(0)
  const [sid,switchTo]=useState(localStorage.getItem('chat')||'main')
  const [draft,write]=useState(localStorage.getItem('draft/'+sid)||'')
  const [error,warn]=useState('')
  const [offline,disconnect]=useState(false)
  const [order,orderMode]=useState('send')
  const [daily,repeat]=useState(false)
  const [paths,scope]=useState('')
  const [sending,busy]=useState(false)
  const [confirm,rollback]=useState<Snapshot['active']|null>(null)
  const [outbox,pending]=useState<{rid:string;sid:string;body:string}|null>(()=>
    JSON.parse(localStorage.getItem('outbox')||'null'))
  const retrying=useRef(false)
  const end=useRef<HTMLDivElement>(null)
  async function refresh(){
    const snapshot=await forkRequest('snapshot') as Snapshot
    disconnect(snapshot.status!=='ok')
    if(snapshot.status==='ok')set(snapshot)
  }
  useEffect(()=>{
    let stopped=false
    async function poll(){
      try {await refresh()}catch{disconnect(true)}
      if(!stopped)setTimeout(poll,750)
    }
    void poll()
    return ()=>{stopped=true}
  },[])
  useEffect(()=>{
    if(!outbox||!data||retrying.current)return
    if(data.messages.some(m=>m.rid===outbox.rid)){
      localStorage.removeItem('outbox')
      if(localStorage.getItem('draft/'+outbox.sid)===outbox.body){
        localStorage.removeItem('draft/'+outbox.sid)
        if(sid===outbox.sid)write('')
      }
      pending(null)
      return
    }
    retrying.current=true
    void forkRequest('send',{sid:outbox.sid,body:outbox.body},outbox.rid)
      .then(reply=>{if(reply.status==='error')warn('Сообщение не принято. Проверьте текст.')})
      .catch(()=>disconnect(true)).finally(()=>{retrying.current=false})
  },[data,outbox,sid])
  async function call(op:string,payload:Data={}){
    const reply=await forkRequest(op,payload)
    warn(({error:'Проверьте параметры и выбранную модель',stale:'Данные изменились. Проверьте редакцию.',
      reconnecting:'Идёт подключение. Повторите действие.',busy:'Дождитесь переключения.'} as Record<string,string>)[reply.status]||'')
    await refresh()
    return reply
  }
  function open(id:string){
    localStorage.setItem('chat',id)
    switchTo(id)
    write(localStorage.getItem('draft/'+id)||'')
    go(0)
  }
  const messages=data?.messages.filter(m=>m.sid===sid)??[]
  const last=messages.at(-1)
  useEffect(()=>{end.current?.scrollIntoView()},[last?.partial,last?.state,last?.rid,tab,sid])
  if(!data)return <div className="empty"><h2>EMRG</h2>{offline?'Восстанавливаем соединение…':'Открываем рабочее пространство…'}</div>
  const chats=[...new Set(['main',...data.messages.map(m=>m.sid),sid])]
  const count=data.cards.filter(c=>['review','waiting','checking','editing'].includes(c.state)).length
  const canSend=data.choices.some(c=>order==='send'?['chat/'+sid,'default'].includes(c.scope):c.scope==='background')
  const active=data.active
  const back=confirm&&confirm.generation===active.generation&&confirm.bundle===active.bundle
    &&confirm.previous===active.previous?confirm:null
  return <ForkContext.Provider value={{data,call}}><div className="shell">
    <aside><div className="brand"><b>e</b> EMRG <small>LIFLEX</small></div>
      {tabs.map((t,i)=><button key={i} aria-pressed={tab===i} onClick={()=>go(i)}>
        <span>{signs[i]}</span>{t}{i===1&&count>0&&<em>{count}</em>}</button>)}
      <hr/><button onClick={()=>open(crypto.randomUUID())}>＋ Новый чат</button>
      <div className="threads">{chats.map(id=><button key={id} aria-pressed={sid===id&&tab===0} onClick={()=>open(id)}>
        {data.messages.find(m=>m.sid===id)?.body.slice(0,40)??(id==='main'?'Основной чат':'Новый чат')}</button>)}</div>
      <footer><small>{offline?'◌ Подключение':'● Локальный профиль'}</small>
        <div>v{active.generation} · {active.bundle.slice(0,9)}</div></footer>
    </aside>
    <main>
      <header><h1>{tabs[tab]}</h1>
        {tab===0&&<PickModel label="Модель чата" scope={'chat/'+sid}/>}
        {tab===1&&<div className="line">
        {active.previous&&<button onClick={()=>back?void call('rollback',back).then(()=>rollback(null)):rollback(active)}>
          {back?'Подтвердить откат на '+back.previous?.slice(0,9):'Откатить версию'}</button>}
        <button disabled={data.draining||data.jobs.includes('upstream')} onClick={()=>call('upstream')}>Проверить оригинал</button></div>}
      </header>
      {(data.draining||data.jobs.length>0||offline)&&<div className="banner">
        {offline?'Восстанавливаем соединение…':data.draining?'Ожидаем завершения задач':'В работе'} · {data.jobs.join(', ')}</div>}
      {error&&<div className="banner fail" role="alert">{error}</div>}
      {tab===1&&data.schedule&&<div className="banner line">
        Ежедневный цикл · {data.schedule.paths.join(', ')} · {new Date(data.schedule.due*1000).toLocaleString('ru')}
        <button onClick={()=>call('unschedule')}>Выключить расписание</button>
      </div>}
      {tab===1&&data.errors.length>0&&<div className="banner">{data.errors.at(-1)}</div>}
      {tab===0?<><div className="feed">
        {!messages.length&&<div className="empty">
          <small>EMRG / LIFLEX</small><h2>{canSend?'С чего начнём?':'Выберите модель для работы'}</h2>
          <p>История хранится на этом компьютере. Запрос и контекст получает выбранный провайдер.</p>
          {!canSend&&<button className="primary" onClick={()=>go(2)}>Настроить провайдера</button>}
        </div>}
        {messages.map(m=><div className="exchange" key={m.rid}>
          <div className="bubble">{m.body}</div><b>EMRG</b>
          <div className="reply">{m.state==='failed'?'Запрос не выполнен · '+m.result:
            m.result||m.partial||(m.state==='inspect'?'Ход был прерван. Проверьте результат.':'Ожидание…')}</div>
        </div>)}<div ref={end}/></div>
        <form className="composer" onSubmit={async e=>{
          e.preventDefault()
          if(sending||outbox||!draft.trim()||!canSend)return
          if(order==='send'){
            const message={rid:crypto.randomUUID(),sid,body:draft}
            localStorage.setItem('outbox',JSON.stringify(message))
            pending(message)
            return
          }
          busy(true)
          try{
            const r=await call('improve',{
              kind:order,dialog:sid,daily:order==="feedback"&&daily,feedback:draft,paths:paths.split(',').map(p=>p.trim()).filter(Boolean)})
            if(r.status==='ok'){
              repeat(false)
              localStorage.removeItem('draft/'+sid)
              if(localStorage.getItem('chat')===sid||!localStorage.getItem('chat'))write('')
              go(1)
            }
          }finally{busy(false)}
        }}>
          {order!=='send'&&<label>Файлы для фоновой модели · через запятую
            <input required value={paths} onChange={e=>scope(e.target.value)} placeholder="emrg/agent.py"/></label>}
          {order==='feedback'&&!data.schedule&&<label>
            <input type="checkbox" checked={daily} onChange={e=>repeat(e.target.checked)}/>
            Повторять каждые 24 часа с этими файлами и выбранной фоновой моделью
          </label>}
          <textarea aria-label="Сообщение" maxLength={100000} disabled={sending||outbox?.sid===sid} value={draft} placeholder="Напишите сообщение…"
            onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){
              e.preventDefault();e.currentTarget.form?.requestSubmit()
            }}} onChange={e=>{write(e.target.value);localStorage.setItem('draft/'+sid,e.target.value)}}/>
          <div className="line"><select aria-label="Режим работы" value={order} onChange={e=>orderMode(e.target.value)}>
            <option value="send">Сообщение</option><option value="order">Поручить правку</option>
            <option value="feedback">Цикл самоулучшения</option></select>
            <button disabled={offline||sending||!!outbox||!draft.trim()||!canSend||(order!=='send'&&data.draining)} className="primary">
              {order==='send'?'Отправить ↑':'Подготовить'}</button></div>
        </form></>:<div className="scroll">
          {tab===1?<ChangesPanel cards={data.cards} selected={null} decide={(id,rev,version,action,comment,scope)=>
            call('decide',{id,rev,version,action,comment,scope})}/>:tab===2?<ProvidersPanel/>:<ModulesPanel/>}
        </div>}
    </main>
  </div></ForkContext.Provider>
}
createRoot(document.getElementById('root')!).render(<App/>)
