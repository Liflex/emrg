import {useContext,useEffect,useEffectEvent,useRef,useState} from 'react'
import {ForkContext} from '../lib/forkContext'
import type {CodexModel,Provider} from '../lib/forkProtocol'
import {effortLabel} from '../lib/modelEffort'

const staleCheck='Результат проверки устарел. Проверьте Codex заново.'
const checkFailed='Не удалось проверить Codex. Повторите проверку.'
const saveFailed='Не удалось подтвердить сохранение. Проверьте профиль и выполните проверку Codex заново.'
const checkErrors = new Map([
  ['codex_missing','Codex CLI не найден. Установите его и повторите проверку.'],
  ['codex_login','Войдите в ChatGPT командой codex login в терминале и повторите проверку.'],
  ['codex_unsupported','Режим изоляции не поддерживается. Проверьте настройки и версию Codex CLI (проверена 0.180.0).'],
  ['codex_account','Не удалось подтвердить рабочее пространство ChatGPT. Проверьте вход и повторите проверку.'],
  ['codex_failed','Проверка Codex не удалась. Повторите проверку.'],
  ['busy','Codex занят. Дождитесь завершения операции и повторите проверку.'],
  ['stale',staleCheck],
])
export function CodexProvider({id,item,onSaved,clearSavedNotice}:{
  id:string; item?:Provider; onSaved:(id:string)=>void; clearSavedNotice:()=>void
}){
  const {data,call}=useContext(ForkContext)
  const [models,setModels]=useState(item?.models??[])
  const [effort,setEffort]=useState(item?.effort??'default')
  const [delegation,setDelegation]=useState(!!item?.delegation)
  const [checked,setChecked]=useState<{ticket:string; catalog:CodexModel[]}>()
  const [checking,setChecking]=useState(false)
  const [saving,setSaving]=useState(false)
  const [dirty,setDirty]=useState(false)
  const [error,setError]=useState('')
  const formRef=useRef<HTMLFormElement>(null)
  const stopCheck=useRef<()=>void>(()=>{})
  const checkOnOpen=useEffectEvent(()=>startCheck())
  useEffect(()=>{
    const dialog=formRef.current?.closest('dialog')
    let cancelled=false
    // A new Codex form mounts after explicit selection. Defer past StrictMode's effect replay.
    if(!id)queueMicrotask(()=>{if(!cancelled)checkOnOpen()})
    function clearCheck(){
      cancelled=true
      stopCheck.current()
      setChecking(false)
      setChecked(undefined)
    }
    dialog?.addEventListener('close',clearCheck)
    return ()=>{
      cancelled=true
      dialog?.removeEventListener('close',clearCheck)
      stopCheck.current()
    }
  },[id])
  useEffect(()=>{
    if(!checked)return
    const expiry=setTimeout(()=>{setChecked(undefined);setError(staleCheck)},9*60_000)
    return ()=>clearTimeout(expiry)
  },[checked])

  const catalog=new Map(checked?checked.catalog.map(({model,efforts})=>[model,efforts]):Object.entries(item?.efforts??{}))
  const unavailable=models.filter(model=>!catalog.has(model))
  const shownModels=checked?[...catalog.keys(),...unavailable]:models
  const efforts=['default',...new Set((catalog.get(models[0])??[]).filter(value=>
    value!=='default'&&models.every(model=>catalog.get(model)?.includes(value))))]
  const supportedEffort=efforts.includes(effort)
  const canEditEffort=models.length>0&&(!!checked||!unavailable.length)&&!checking&&!saving
  const revokeOnly=!!item?.delegation&&!delegation&&effort===item.effort&&
    models.length===item.models.length&&models.every(model=>item.models.includes(model))
  const canSave=!saving&&!checking&&(revokeOnly||!!checked&&models.length>0&&!unavailable.length&&supportedEffort)

  function startCheck(){
    clearSavedNotice()
    stopCheck.current()
    setChecked(undefined)
    setError('')
    setChecking(true)
    let stopped=false
    let nextPoll:ReturnType<typeof setTimeout>|undefined
    const timeLimit=setTimeout(()=>fail('Codex не ответил за 40 секунд. Повторите проверку.'),40_000)
    function stop(){
      stopped=true
      clearTimeout(nextPoll)
      clearTimeout(timeLimit)
    }
    function fail(message:string){
      stop()
      setChecking(false)
      setError(message)
    }
    stopCheck.current=stop
    async function poll(ticket?:string){
      try{
        const reply=await call('codex_check',ticket?{ticket}:{})
        if(stopped)return
        if((reply.status==='checking'||reply.status==='ok')&&(!reply.ticket||(ticket&&ticket!==reply.ticket))){
          fail(staleCheck)
        }else if(reply.status==='checking'){
          nextPoll=setTimeout(()=>void poll(reply.ticket),600)
        }else if(reply.status==='ok'&&reply.ticket&&reply.catalog?.length){
          stop()
          setChecked({ticket:reply.ticket,catalog:reply.catalog})
          setChecking(false)
        }else{
          fail(reply.status==='ok'&&reply.catalog?'Codex не вернул доступных моделей.':
            checkErrors.get(reply.status)??checkFailed)
        }
      }catch{
        if(!stopped)fail(checkFailed)
      }
    }
    void poll()
  }

  return <form ref={formRef} data-editing={dirty||checking||saving?'true':undefined} onChange={()=>{
    setDirty(true)
    clearSavedNotice()
  }} onReset={()=>{
    stopCheck.current()
    setChecking(false)
    setChecked(undefined)
    setError('')
    setDirty(false)
    setModels(item?.models??[])
    setEffort(item?.effort??'default')
    setDelegation(!!item?.delegation)
    clearSavedNotice()
  }} onSubmit={async e=>{
    e.preventDefault()
    if(!canSave)return
    const form=e.currentTarget
    const name=String(new FormData(form).get('id'))
    if(data.providers.some(p=>p.id===name&&(!id||p.kind!=='codex'))){
      setError('Это имя уже занято. Укажите другое имя.')
      return
    }
    setSaving(true)
    setChecked(undefined)
    setError('')
    try{
      const provider=revokeOnly?{kind:'codex',id:name,revoke_delegation:true}:
        {kind:'codex',id:name,models,effort,delegation,ticket:checked?.ticket}
      const {status}=await call('provider',{provider})
      if(!form.isConnected)return
      if(status==='ok'){
        setDirty(false)
        onSaved(name)
      }else if(status==='codex_account'){
        setError('Учётная запись ChatGPT изменилась. Создайте профиль с новым именем. Выбор моделей для чатов и фоновых задач сохранится за прежним профилем.')
      }else if(status==='codex_in_use'){
        setError('Удаляемая модель ещё используется. Смените её в чате или в разделе «Выбор моделей» и проверьте Codex заново.')
      }else{
        setError(checkErrors.get(status)??saveFailed)
      }
    }catch{
      if(form.isConnected)setError(saveFailed)
    }finally{
      if(form.isConnected)setSaving(false)
    }
  }}>
    <label>Имя<input required name="id" readOnly={!!id} disabled={saving} pattern="[a-zA-Z0-9][a-zA-Z0-9_\-]*" placeholder="codex" defaultValue={id||'codex'}/></label>
    {id?<p>Чтобы сохранить изменения профиля, обновите список моделей кнопкой «Проверить Codex».</p>:
      <p>Для входа в ChatGPT выполните <code>codex login</code> в терминале. После проверки выберите модели и сохраните профиль.</p>}
    <div className="line">
      <button type="button" disabled={checking||saving} onClick={startCheck}>Проверить Codex</button>
      {checking&&<button type="button" onClick={()=>{
        stopCheck.current()
        setChecking(false)
      }}>Остановить ожидание</button>}
    </div>
    <output>{checking?'Проверяем вход и доступные модели…':checked?'Проверка завершена. Выберите модели для профиля.':''}</output>
    {shownModels.length>0&&<fieldset style={{minWidth:0,padding:"0 12px 10px",border:"1px solid #44494d",borderRadius:10}} disabled={!checked||saving}>
      <legend>Модели Codex</legend>
      {shownModels.map(model=><label key={model}><input type="checkbox" checked={models.includes(model)} onChange={e=>{
        setModels(e.target.checked?[...models,model]:models.filter(selected=>selected!==model))
      }}/> {model}{checked&&!catalog.has(model)&&' (недоступна)'}</label>)}
    </fieldset>}
    <label>Уровень рассуждений<select value={effort} disabled={!canEditEffort} onChange={e=>setEffort(e.target.value)}>
      {!supportedEffort&&<option value={effort} disabled={canEditEffort}>{effortLabel(effort)}{canEditEffort&&' (недоступен)'}</option>}
      {efforts.map(value=><option key={value} value={value}>{effortLabel(value)}</option>)}
    </select></label>
    {!models.length&&<small>Выберите хотя бы одну модель, чтобы настроить уровень рассуждений.</small>}
    <label><input type="checkbox" checked={delegation} disabled={saving} onChange={e=>setDelegation(e.target.checked)}/> Разрешить подзадачи из других провайдеров</label>
    <p><small>Codex работает с текстом. Изображения не поддерживаются. Ответ появится после проверки всего шага.</small></p>
    <div className="line">
      {revokeOnly&&<small>Отключение подзадач не требует проверки Codex.</small>}
      <button type="submit" className="primary" disabled={!canSave}>Сохранить</button>
      <button type="reset" disabled={saving}>Сбросить ввод</button>
    </div>
    {saving&&<p role="status">Сохраняем профиль…</p>}
    {error&&<p role="alert" className="fail">{error}</p>}
  </form>
}
