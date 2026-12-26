import {useCallback,useEffect,useRef,useState} from 'react'
import {forkRequest,type Choice,type Provider,type Reply} from '../lib/forkProtocol'
import {effortLabel} from '../lib/modelEffort'

type Catalog = Reply & {providers:Provider[]; choices:Choice[]}

export function LocalModelChip({sid,connected}:{sid:string|null;connected:boolean}){
  const scope=sid?'chat/'+sid:'default'
  const wrap=useRef<HTMLSpanElement>(null)
  const sequence=useRef(0)
  const [catalog,setCatalog]=useState<Catalog>()
  const [open,setOpen]=useState(false)
  const [busy,setBusy]=useState(false)
  const [failed,setFailed]=useState(false)
  const [problem,setProblem]=useState('')
  const [offset,setOffset]=useState(0)

  const load=useCallback(async()=>{
    const seq=++sequence.current
    try{
      const data=await forkRequest('model_state',{sid}) as Catalog
      if(seq!==sequence.current)return
      if(data.status!=='ok')throw Error()
      setCatalog(data)
      setFailed(false)
    }catch{
      if(seq===sequence.current)setFailed(true)
    }
  },[sid])
  useEffect(()=>{
    void load()
    window.addEventListener('liflex-models-changed',load)
    return ()=>{
      sequence.current++
      window.removeEventListener('liflex-models-changed',load)
    }
  },[load,connected])
  useEffect(()=>{
    if(!open)return
    function outside(e:MouseEvent){if(!wrap.current?.contains(e.target as Node))setOpen(false)}
    function escape(e:KeyboardEvent){if(e.key==='Escape')setOpen(false)}
    function position(){
      const left=wrap.current?.getBoundingClientRect().left??0
      setOffset(Math.max(8-left,Math.min(0,window.innerWidth-left-324)))
    }
    position()
    window.addEventListener('resize',position)
    window.addEventListener('mousedown',outside)
    window.addEventListener('keydown',escape)
    return ()=>{
      window.removeEventListener('resize',position)
      window.removeEventListener('mousedown',outside)
      window.removeEventListener('keydown',escape)
    }
  },[open])

  const selected=catalog?.choices.find(c=>c.scope===scope)
  const fallback=catalog?.choices.find(c=>c.scope==='default')
  const active=selected??fallback
  const provider=catalog?.providers.find(p=>p.id===active?.provider && p.models.includes(active.model))
  const levels=active&&provider?.kind==='codex'?provider.efforts?.[active.model]:undefined
  const name=active&&provider?active.provider+' / '+active.model:'Выбрать модель'
  const context=sid?'Этот чат':'Новые чаты'
  function settings(){
    setOpen(false)
    window.dispatchEvent(new Event('liflex-providers'))
  }
  async function change(choice?:Choice){
    if(busy)return
    setBusy(true)
    setProblem('')
    try{
      const reply=await forkRequest('select',choice?{...choice,scope}:{scope,clear:true})
      if(reply.status!=='ok')throw Error()
      setOpen(false)
    }catch{
      setProblem('Не удалось подтвердить выбор. Проверьте настройки.')
      setOpen(true)
    }finally{
      await load()
      setBusy(false)
    }
  }
  return <span className="model-chip-wrap local-model" ref={wrap}>
    <button type="button" className={'conn-chip model-chip'+(selected&&sid?' own':'')}
      data-testid="conn-status" aria-haspopup="menu" aria-expanded={open}
      title={context+' · '+name+(provider?.vision?' · С изображениями':provider?' · Без изображений':'')}
      disabled={busy} onClick={()=>{if(!open){void load();setProblem('')}setOpen(!open)}}>
      <span className={'conn-dot '+(connected?'green':'gray')}/>
      <span className="model-menu-name">{name}</span> ▾
    </button>
    {active&&provider&&levels?.length?<select aria-label="Уровень рассуждений в чате"
      title={context+' · Уровень рассуждений со следующего сообщения'}
      disabled={busy||failed} value={active.effort??''}
      onChange={event=>void change({...active,effort:event.target.value})}>
      <option value="">Профиль · {effortLabel(provider.effort??'default')}</option>
      {['default',...levels].map(level=><option key={level} value={level}>{effortLabel(level)}</option>)}
    </select>:provider?.kind==='codex'&&!levels?<button className="conn-chip model-chip" type="button"
      onClick={settings}>Проверить уровни</button>:null}
    {open&&<div role="menu" aria-label="Выбор модели" data-testid="model-menu" className="model-menu" style={{left:offset}}>
      <div className="model-menu-empty">{context} · со следующего сообщения</div>
      {problem&&<div role="alert" className="model-menu-empty">{problem}</div>}
      {failed?<button type="button" role="menuitem" className="model-menu-item" onClick={()=>void load()}>Повторить загрузку</button>
        :!catalog?<div className="model-menu-empty">Загружаем модели…</div>
        :!catalog.providers.length?<div className="model-menu-empty">Сначала подключите Codex или другой провайдер.</div>:<>
          {sid&&fallback&&<button type="button" role="menuitemradio" aria-checked={!selected}
            className={'model-menu-item'+(!selected?' active':'')} disabled={busy}
            onClick={()=>void change()}>Как в новых чатах · {fallback.model}</button>}
          {catalog.providers.flatMap(p=>p.models.map(model=>{
            const current=selected?.provider===p.id&&selected.model===model
            return <button type="button" role="menuitemradio" key={JSON.stringify([p.id,model])}
              className={'model-menu-item'+(current?' active':'')} aria-checked={current} disabled={busy}
              onClick={()=>current?setOpen(false):void change({scope,provider:p.id,model})}>
              <span className="model-menu-name">{p.id} / {model}</span>
              {current&&<span aria-hidden>✓</span>}
            </button>
          }))}
        </>}
      <button type="button" role="menuitem" className="model-menu-item local-model-settings"
        onClick={settings}>{catalog?.providers.length?'Настроить провайдеров':'Подключить провайдера'}</button>
    </div>}
  </span>
}
