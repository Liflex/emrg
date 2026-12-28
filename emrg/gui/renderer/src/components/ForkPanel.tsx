import {useEffect,useRef,useState} from 'react'
import {initial,useWindowPart,windowRendered,refreshWindow,pending as waiting} from '../lib/windowHandoff'
import {Initiatives} from './Initiatives'
import {useI18n} from '../lib/i18n'
import {ChangesPanel} from './ChangesPanel'
import {ModulesPanel} from './ModulesPanel'
import {PickModel,ProvidersPanel} from './ProvidersPanel'
import {UpstreamWatch} from './UpstreamWatch'
import {ForkContext} from '../lib/forkContext'
import {forkRequest,type Data,type Snapshot} from '../lib/forkProtocol'
import {initiativeReviewAvailable} from '../lib/changes'
import {PersonaPanel} from './PersonaPanel'
import {FeatureLog} from './FeatureLog'

const jobNames:Record<string,string>={upstream_review:'Разбор оригинала',codex_check:'Проверка Codex',chat:'Ответ в чате',terminal:'Терминал',cycle:'Самоулучшение',recheck:'Повторная проверка',
  revise:'Доработка',condition:'Проверка условия',compact:'Сжатие истории',save_image:'Сохранение изображения',
  save_attachment:'Сохранение вложения',write_file:'Запись файла',improve:'Подготовка изменений'}
const tabs = ['forkTabs.changes','forkTabs.providers','forkTabs.modules','notes.title','persona.persona','persona.knowledge']

export function ForkPanel({sid,onChat}:{sid:string|null;onChat:(id:string,message?:string)=>void}){
  const {t}=useI18n()
  const [opened,markOpen]=useState(false)
  const dialog=useRef<HTMLDialogElement>(null)
  const [data,set]=useState<Snapshot>()
  const [saved]=useState(()=>initial('panel',{open:false,tab:0,expanded:false,paths:'',feedback:'',kind:'order',daily:false}))
  const [tab,go]=useState(()=>Number.isInteger(saved.tab)&&saved.tab>=0&&saved.tab<tabs.length?saved.tab:0)
  const [progress,notify]=useState(waiting)
  const proposal=useRef<HTMLFormElement>(null)
  const [notice,warn]=useState('')
  const [offline,disconnect]=useState(false)
  const [confirm,rollback]=useState<Snapshot['active']>()
  const rollbackButton=useRef<HTMLButtonElement>(null)
  const [busy,wait]=useState(false)
  const [rollingBack,setRollingBack]=useState(false)

  const [changed,setChanged]=useState(false)
  const [count,setCount]=useState(0)
  useWindowPart('panel',()=>{
    const el=dialog.current
    if(busy || rollingBack || el?.querySelector('form[data-editing]') ||
       el?.querySelector<HTMLInputElement>('input[type=password]')?.value) return undefined
    const form=proposal.current
    const fields=form && new FormData(form)
    return {open:!!el?.open,tab,expanded:!!form?.closest('details')?.open,
      paths:fields?.get('paths')??saved.paths,feedback:fields?.get('feedback')??saved.feedback,
      kind:fields?.get('kind')??saved.kind,daily:fields?.has('daily')??saved.daily}
  })
  const modelVersion=useRef('')
  const request=useRef(0)
  const pending=useRef(false)
  async function refresh(force=false){
    if(pending.current&&!force)return false
    const seq=++request.current
    pending.current=true
    const open=dialog.current?.open
    try{
      const reply=await forkRequest(open?'snapshot':'badge') as Snapshot & {count:number;generation:number}
      if(seq!==request.current)return false
      disconnect(reply.status!=='ok')
      if(reply.status!=='ok') modelVersion.current=''
      const generation=reply.active?.generation??reply.generation
      const version=String(generation)+'/'+String(reply.model_revision)
      if(reply.status==='ok'&&!reply.sourceChanged&&version!==modelVersion.current){
        modelVersion.current=version
        window.dispatchEvent(new Event('liflex-models-changed'))
      }
      if(reply.status!=='ok')return false
      requestAnimationFrame(()=>{void windowRendered().catch(()=>{})})
      setChanged(!!reply.sourceChanged)
      if(reply.sourceChanged) void refreshWindow(reply.active?.generation??reply.generation,notify)
      if(open){
        set(reply)
        setCount(reply.cards.filter(c=>['review','waiting','checking','editing','rechecking'].includes(c.state)).length)
      }else setCount(reply.count)
      return !!open&&!reply.sourceChanged
    }catch{
      if(seq===request.current)disconnect(true)
      return false
    }
    finally{if(seq===request.current)pending.current=false}
  }
  function show(index:number){
    markOpen(true)
    go(index)
    dialog.current?.showModal()
    void refresh(true)
  }
  useEffect(()=>{
    function providers(){show(1)}
    function changes(){show(0)}
    function persona(){show(4)}
    window.addEventListener('liflex-changes',changes)
    window.addEventListener('liflex-providers',providers)
    window.addEventListener('liflex-persona',persona)
    if(saved.open && !dialog.current?.open){markOpen(true);dialog.current?.showModal()}
    void refresh()
    const timer=setInterval(refresh,2000)
    return ()=>{
      clearInterval(timer)
      window.removeEventListener('liflex-changes',changes)
      window.removeEventListener('liflex-providers',providers)
      window.removeEventListener('liflex-persona',persona)
    }
  },[])
  async function call(op:string,payload:Data={},localNotice=false){
    const reply=await forkRequest(op,payload).catch(()=>({status:'offline'} as const))
    if(op==='initiative'&&'initiative' in reply&&reply.initiative){
      const initiative=reply.initiative
      set(snapshot=>snapshot&&({...snapshot,initiative}))
    }
    warn(localNotice?'':({error:'Проверьте параметры и выбранную модель.',stale:'Данные изменились. Проверьте редакцию.',
      needs_model:op==='upstream_daily'?'Для разбора обновлений выберите фоновую модель в «Провайдерах».':
        'Для доработки выберите модель самоулучшения в «Провайдерах».',
      offline:'Связь прервалась. Проверьте результат в очереди перед повтором.',
      reopen:'Идёт обновление интерфейса.',
      reconnecting:'Идёт подключение. Повторите действие.',busy:'Дождитесь переключения.'} as Record<string,string>)[reply.status]||'')
    await refresh(true)
    return reply
  }
  const active=data?.active
  const back=confirm&&confirm.generation===active?.generation&&confirm.bundle===active.bundle
    &&confirm.previous===active.previous?confirm:null
  const disconnected=offline||changed
  function showRollback(){
    rollback(active)
    rollbackButton.current?.focus()
  }
  async function confirmRollback(){
    if(!back||rollingBack||disconnected||data?.draining)return
    setRollingBack(true)
    rollback(undefined)
    try { await call('rollback',back) }
    finally { setRollingBack(false) }
  }
  return <>
    <button className="rail-item liflex-button" aria-label={t('forkTabs.changes')} onClick={()=>show(0)}>
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
        <path d="M4 7h15m-4-4 4 4-4 4M20 17H5m4-4-4 4 4 4"/>
      </svg>
      {(changed||!!count)&&<sup>{changed?'!':count}</sup>}<span className="rail-tip" role="tooltip">{t('forkTabs.changes')}</span>
    </button>
    <dialog className="liflex-panel" ref={dialog} onClose={()=>{markOpen(false);rollback(undefined)}} aria-label="EMRG Liflex">
      <div className="line">
        <small>{t('forkTabs.core')} · {active?.bundle.slice(0,9)} {data?.windowVersion&&'· '+t('forkTabs.window')+' '+data.windowVersion}</small>
        <button style={{marginInlineStart:'auto'}} aria-label={t('forkTabs.close')} onClick={()=>dialog.current?.close()}>✕</button>
      </div>
      <nav className="liflex-fork-tabs" aria-label={t('forkTabs.navigation')}>
        {tabs.map((name,i)=><button key={name} type="button" aria-pressed={tab===i} onClick={()=>go(i)}>{t(name)}</button>)}
      </nav>
      {!data&&!offline&&<p role="status">Загружаем очередь…</p>}
      {offline&&<p role="status">Восстанавливаем соединение…</p>}
      {changed&&<p role="status">{progress}</p>}
      {notice&&<p className="fail" role="alert">{notice}</p>}
      {data&&active&&<ForkContext.Provider value={{data,call}}>
        {data.draining&&<p role="status">{data.jobs.includes('terminal')
          ?'Чтобы завершить обновление, закройте вкладки терминалов после выполнения команд.'
          :'Обновление начнётся после завершения активных задач.'}</p>}
        <div hidden={tab!==0}>
          <UpstreamWatch/>
          <div className="line">
            <button disabled={data.draining} onClick={()=>call('reload_source',{generation:active.generation})}>Перечитать исходники</button>
            {active.previous&&<button ref={rollbackButton} disabled={data.draining||disconnected||rollingBack}
              onClick={()=>back?void confirmRollback():showRollback()}>
              {back?t('initiative.rollbackConfirm',{revision:back.previous?.slice(0,9)}):t('initiative.rollback')}</button>}
            {back&&<button onClick={()=>{rollback(undefined);rollbackButton.current?.focus()}}>{t('initiative.rollbackCancel')}</button>}
            <small role="status">{data.jobs.filter(job=>job!=='upstream')
              .map(job=>job==='initiative'?t('initiative.reason.running'):jobNames[job]??'Фоновая задача').join(' · ')}</small>
          </div>
          {data.schedule&&<p>Ежедневно · {data.schedule.paths.join(', ')} <button onClick={()=>call('unschedule')}>Выключить расписание</button></p>}
          {data.errors.length>0&&<p className="fail">{data.errors.at(-1)}</p>}
          <details open={saved.expanded}><summary>Предложить правку или запустить самоулучшение</summary>
            <form ref={proposal} onSubmit={async e=>{
              e.preventDefault()
              const form=e.currentTarget
              const f=new FormData(form)
              const kind=f.get('kind')
              wait(true)
              try{
                const r=await call('improve',{kind,dialog:sid||'main',daily:kind==='feedback'&&f.has('daily'),
                  feedback:f.get('feedback'),paths:String(f.get('paths')).split(',').map(p=>p.trim()).filter(Boolean)})
                if(r.status==='ok')form.reset()
              }finally{wait(false)}
            }}>
              <label>Файлы через запятую<input required defaultValue={saved.paths} name="paths" placeholder="emrg/agent.py"/></label>
              <label>Задача<textarea required defaultValue={saved.feedback} name="feedback"/></label>
              <div className="line">
                <select defaultValue={saved.kind} name="kind" aria-label="Режим работы"><option value="order">Поручить правку</option>
                  <option value="feedback">Цикл самоулучшения</option></select>
                {!data.schedule&&<label><input type="checkbox" defaultChecked={saved.daily} name="daily"/> Повторять цикл каждые сутки</label>}
                <button className="primary" disabled={busy||data.draining||!data.choices.some(c=>c.scope==='background')}>Подготовить</button>
              </div>
              <PickModel scope="background" label="Фоновая модель"/>
            </form>
          </details>
          <ChangesPanel cards={data.cards} selected={null} background={data.choices.some(c=>c.scope==='background')}
            generation={active.generation} disabled={disconnected||rollingBack}
            initiativeAllowed={!data.draining&&initiativeReviewAvailable(data.initiative)} refresh={()=>refresh(true)}
            rollback={active.previous&&!data.draining&&!disconnected&&!rollingBack
              ?{current:active.bundle,previous:active.previous,request:showRollback}:undefined}
            decide={(id,rev,version,action,comment,scope)=>call('decide',{id,rev,version,action,comment,scope},
              data.cards.some(card=>card.id===id&&card.source==='initiative'))}/>
          <FeatureLog generation={active.generation} active={opened&&tab===0}
            disabled={disconnected||rollingBack||data.draining} send={forkRequest}/>
        </div>
        {tab===1&&<>{sid&&<PickModel scope={'chat/'+sid} label="Текущий чат"/>}<ProvidersPanel/></>}
        {tab===2&&<ModulesPanel/>}
        <div hidden={tab!==3}>
          <Initiatives key={sid||''} sid={sid} active={opened&&tab===3} send={forkRequest} disconnected={disconnected}
            initiative={data.initiative} generation={active.generation} draining={data.draining}
            operate={payload=>call('initiative',payload,true)}
            onChat={(id,message)=>{dialog.current?.close();onChat(id,message)}}/>
        </div>
        {opened&&(tab===4||tab===5)&&<PersonaPanel key={active.generation}
          section={tab===4?'persona':'knowledge'} sid={sid}
          disabled={disconnected||rollingBack||data.draining}/>}
      </ForkContext.Provider>}
    </dialog>
  </>
}
