import {html,render,useState,useEffect,useRef} from '../node_modules/htm/preact/standalone.module.js'

const api = (op,body={},rid=crypto.randomUUID())=>window.liflex.request(op,body,rid)
const views = ['Чаты','Изменения','Провайдеры','Модули']
const signs = ['◫','⇄','◎','◇']
const actions = {accept:'Принять',condition:'Принять с условием',revise:'На доработку',
  comment:'Комментировать',defer:'Отложить',reject:'Отклонить',cancel:'Отменить'}
const states = {review:'На проверке',deferred:'Отложено',editing:'Доработка',checking:'Проверяем условие',
  waiting:'Ожидание завершения задач',committed:'Перезапуск',applied:'Применено',
  rejected:'Отклонено',cancelled:'Отменено',rolled_back:'Выполнен откат',blocked:'Заблокировано'}
const notices = {stale:'Редакция изменилась. Проверьте предложение.',busy:'Дождитесь окончания операции.',
  error:'Не удалось выполнить действие. Проверьте настройки.',unchecked:'Повторите проверки.',
  reconnecting:'Подключение восстанавливается',offline:'Контроллер недоступен',
  rollback_required:'Для изменения версии нужен откат',closed:'Решение больше недоступно'}
const sources = {feedback:'Самоулучшение',order:'Поручение',upstream:'Оригинал'}
const checks = {syntax:'Синтаксис',paths:'Файлы',supported:'Совместимость',modules:'Модули',
  policy:'Правила',startup:'Пробный запуск',ok:'Итог'}

function Model({app,scope,label}){
  const choice=app.data.choices.find(c=>c.scope===scope)
  const value=choice?JSON.stringify([choice.provider,choice.model]):''
  function select(e){
    const [provider,model]=JSON.parse(e.currentTarget.value)
    app.call('select',{scope,provider,model})
  }
  return html`<label>${label}<select aria-label=${label} onChange=${select} value=${value}>
    <option value="" selected=${!choice} disabled>${scope.startsWith('chat/')?'По умолчанию':'Выберите модель'}</option>
    ${app.data.providers.flatMap(p=>p.models.map(m=>html`<option value=${JSON.stringify([p.id,m])}>${p.id} / ${m}</option>`))}
  </select></label>`
}

function Providers({app}){
  const [selected,pick]=useState('')
  const [message,setMessage]=useState('')
  const item=app.data.providers.find(p=>p.id===selected)
  async function save(e){
    e.preventDefault()
    const form=e.currentTarget, f=new FormData(form)
    const provider={id:f.get('id'),url:f.get('url'),models:f.get('models').split(',').map(s=>s.trim()),
      context_window:Number(f.get('limit')),vision:f.has('vision')}
    const reply=await app.call('provider',{provider,secret:f.get('secret')||(f.has('clear')?'':null)})
    form.elements.secret.value=''
    if(reply.status==='ok'){
      pick(provider.id)
      setMessage('Профиль сохранён')
    }else setMessage('Проверьте адрес, модели и ключ. HTTP разрешён только для локального адреса. При смене адреса заново укажите ключ.')
  }
  return html`<div class="settings"><article>
    <h2>Выбор моделей</h2><p>Провайдер получает запрос и контекст задачи. Смена модели действует со следующего хода.</p>
    <${Model} app=${app} scope="default" label="Новые чаты"/>
    <${Model} app=${app} scope="background" label="Самоулучшение"/>
    <p>Профили хранятся на этом компьютере. Ключи защищены учётной записью Windows.</p>
  </article><article>
    <h2>Провайдер</h2><div class="line"><button onClick=${()=>pick('')}>＋ Новый</button>
    ${app.data.providers.map(p=>html`<button aria-pressed=${p.id===selected} onClick=${()=>pick(p.id)}>${p.id}</button>`)}</div>
    <form key=${selected} onSubmit=${save}>
      <label>Имя<input required name="id" readonly=${!!item} pattern="[a-zA-Z0-9][a-zA-Z0-9_\\-]*" placeholder="local" defaultValue=${item?.id||''}/></label>
      <label>Адрес API<input required type="url" name="url" placeholder="http://127.0.0.1:11434/v1" defaultValue=${item?.url||''}/></label>
      <label>Модели через запятую<input required name="models" defaultValue=${item?.models.join(', ')||''}/></label>
      <label>Ключ API<input type="password" name="secret" autocomplete="new-password" placeholder=${item?.has_key?'Сохранён':'Необязателен'}/></label>
      ${item?.has_key&&html`<label><input type="checkbox" name="clear"/>Удалить ключ</label>`}
      <label>Контекст в токенах<input required type="number" min="1" name="limit" defaultValue=${item?.context_window||131072}/></label>
      <label><input type="checkbox" name="vision" defaultChecked=${item?.vision}/>Поддержка изображений</label>
      <button class="primary">Сохранить</button> <output>${message}</output>
    </form>
  </article></div>`
}

function Modules({app}){
  const {modules,active}=app.data
  return html`<div class="settings">
    ${!modules.length&&html`<article>Нет установленных модулей</article>`}
    ${modules.map(m=>html`<article>
      <small>Личный модуль · ${m.version}</small><h2>${m.view?.title||m.id}</h2>
      <p>${m.id} · ${m.permissions.join(', ')}</p>
      ${m.enabled&&m.view?.fields.map(k=>html`<pre>${k} · ${k==='generation'?active.generation:active.bundle}</pre>`)}
      <p>${m.error||'Смена состава вернёт ожидающие предложения на проверку.'}</p>
      <button disabled=${!!m.error} onClick=${()=>app.call('module',{id:m.id,enabled:!m.enabled,grants:m.enabled?[]:m.permissions})}>
        ${m.enabled?'Отключить':'Разрешить и включить'}</button>
    </article>`)}
  </div>`
}

function Review({c,app}){
  const [comment,write]=useState(''),[omit,exclude]=useState([]),[busy,lock]=useState(false)
  const open=['review','deferred'].includes(c.state)
  async function decide(action){
    lock(true)
    const scope=action==='condition'&&omit.length?{omit}:undefined
    try{await app.call('decide',{id:c.id,rev:c.rev,version:c.version,comment,action,scope})}
    finally{lock(false)}
  }
  function button(action){
    const available=action==='comment'||(action==='defer'&&c.state==='waiting')||
      (action==='cancel'?['checking','waiting','editing','blocked'].includes(c.state):open)
    if(!available)return null
    const disabled=busy||(['condition','comment','revise'].includes(action)&&!comment.trim())||
      (['accept','condition'].includes(action)&&!c.checks.ok)||(action==='accept'&&omit.length>0)||
      (action==='condition'&&omit.length===c.paths.length)
    return html`<button disabled=${disabled} class=${action==='accept'?'primary':''} onClick=${()=>decide(action)}>${actions[action]}</button>`
  }
  return html`<article>
    <small>${states[c.state]} · Редакция ${c.rev} · База ${c.base.slice(0,10)}</small>
    <h2>${c.summary}</h2>
    <div class="line">${Object.entries(c.checks).map(([k,v])=>html`<span class=${v?'pass':'fail'}>${v?'✓':'×'} ${checks[k]||k}</span>`)}</div>
    <div class="fail">${c.blockers.join(' · ')}</div>
    ${c.risks.map(r=>html`<p>${r}</p>`)}
    <p>Модули · ${c.modules.join(', ')||'нет'}　 Права · ${c.permissions.join(', ')||'нет'}</p>
    <details open><summary>Изменения · ${c.paths.length}</summary><pre>${c.diff||'Нет сравнения'}</pre></details>
    ${c.previous_diff&&html`<details><summary>Прошлая редакция</summary><pre>${c.previous_diff}</pre></details>`}
    ${c.comments.map(s=>html`<blockquote>${s}</blockquote>`)}
    <label>Комментарий<textarea value=${comment} onInput=${e=>write(e.target.value)}/></label>
    ${open&&c.paths.length>1&&html`<fieldset>
      <legend>Исключить файлы при принятии с условием</legend>
      ${c.paths.map(p=>html`<label><input type="checkbox" checked=${omit.includes(p)}
        onChange=${e=>exclude(e.target.checked?[...omit,p]:omit.filter(x=>x!==p))}/>${p}</label>`)}
      <small>При выборе файлов автоматически проверяется только их исключение.
        Для других условий оставьте список пустым и опишите задачу.</small></fieldset>`}
    ${open&&html`<p>Принятие переключит эту папку Git на локальную ветку проверенной версии после завершения задач.</p>`}
    <div class="line">${Object.keys(actions).map(button)}</div>
  </article>`
}

function Changes({app}){
  const [id,pick]=useState(null)
  const cards=app.data.cards
  const c=cards.find(x=>x.id===id)||cards[0]
  if(!c)return html`<div class="empty"><h2>Пока нет предложений</h2>
    <p>Поручите правку в чате или проверьте обновления оригинала.</p></div>`
  return html`<section class="changes">
    <div class="queue">${cards.map(x=>html`<button aria-pressed=${x.id===c.id} onClick=${()=>pick(x.id)}>
      <small>${sources[x.source]||x.source} · ${states[x.state]}</small>${x.summary}</button>`)}</div>
    <${Review} key=${c.id+'-'+c.version} app=${app} c=${c}/>
  </section>`
}

function Chat({app,sid,go}){
  const [draft,write]=useState(localStorage.getItem('draft/'+sid)||'')
  const [mode,choose]=useState('send'),[paths,scope]=useState(''),[daily,repeat]=useState(false)
  const [sending,busy]=useState(false)
  const messages=app.data.messages.filter(m=>m.sid===sid)
  const last=messages.at(-1),end=useRef(null)
  useEffect(()=>{end.current?.scrollIntoView()},[last?.partial,last?.state,last?.rid])
  useEffect(()=>{
    if(!app.pending&&!localStorage.getItem('draft/'+sid))write('')
  },[app.pending])
  const canSend=app.data.choices.some(c=>mode==='send'?['chat/'+sid,'default'].includes(c.scope):c.scope==='background')
  const disabled=sending||!draft.trim()||app.offline||!canSend||!!app.pending||(mode!=='send'&&app.data.draining)
  async function submit(e){
    e.preventDefault()
    if(disabled)return
    if(mode==='send'){
      const message={rid:crypto.randomUUID(),sid,body:draft}
      localStorage.setItem('outbox',JSON.stringify(message))
      app.enqueue(message)
      return
    }
    busy(true)
    try{
      const result=await app.call('improve',{kind:mode,dialog:sid,daily:mode==='feedback'&&daily,
        feedback:draft,paths:paths.split(',').map(p=>p.trim()).filter(Boolean)})
      if(result.status==='ok'){
        localStorage.removeItem('draft/'+sid)
        write('')
        go(1)
      }
    }finally{busy(false)}
  }
  return html`<div class="feed">
    ${!messages.length&&html`<div class="empty">
      <small>EMRG / LIFLEX</small><h2>${canSend?'С чего начнём?':'Выберите модель для работы'}</h2>
      <p>История хранится на этом компьютере. Запрос и контекст получает выбранный провайдер.</p>
      ${!canSend&&html`<button class="primary" onClick=${()=>go(2)}>Настроить провайдера</button>`}
    </div>`}
    ${messages.map(m=>html`<div class="exchange" key=${m.rid}>
      <div class="bubble">${m.body}</div><b>EMRG</b>
      <div class="reply">${m.state==='failed'?'Запрос не выполнен · '+m.result:
        m.result||m.partial||(m.state==='inspect'?'Ход был прерван. Проверьте результат.':'Ожидание…')}</div>
    </div>`)}
    <div ref=${end}/>
  </div>
  <form class="composer" onSubmit=${submit}>
    ${mode!=='send'&&html`<label>Файлы для фоновой модели · через запятую
      <input required value=${paths} onInput=${e=>scope(e.target.value)} placeholder="emrg/agent.py"/></label>`}
    ${mode==='feedback'&&!app.data.schedule&&html`<label>
      <input type="checkbox" checked=${daily} onChange=${e=>repeat(e.target.checked)}/>
      Повторять каждые 24 часа с этими файлами и выбранной фоновой моделью</label>`}
    <textarea aria-label="Сообщение" maxlength="100000" disabled=${sending||app.pending?.sid===sid} value=${draft} placeholder="Напишите сообщение…"
      onKeyDown=${e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();e.currentTarget.form.requestSubmit()}}}
      onInput=${e=>{write(e.target.value);localStorage.setItem('draft/'+sid,e.target.value)}}/>
    <div class="line"><select aria-label="Режим работы" value=${mode} onChange=${e=>choose(e.target.value)}>
      <option value="send">Сообщение</option><option value="order">Поручить правку</option>
      <option value="feedback">Цикл самоулучшения</option></select>
      <button disabled=${disabled} class="primary">${mode==='send'?'Отправить ↑':'Подготовить'}</button>
    </div>
  </form>`
}

function App(){
  const [data,set]=useState(null), [tab,go]=useState(0), [error,warn]=useState('')
  const [offline,disconnect]=useState(false),[sid,switchTo]=useState(localStorage.getItem('chat')||'main')
  const [pending,enqueue]=useState(()=>JSON.parse(localStorage.getItem('outbox')||'null'))
  const [back,confirm]=useState(null)
  const retrying=useRef(false)
  async function refresh(){
    const next=await api('snapshot')
    disconnect(next.status!=='ok')
    if(next.status==='ok')set(next)
  }
  useEffect(()=>{
    let stopped=false
    async function poll(){
      try{await refresh()}catch{disconnect(true)}
      if(!stopped)setTimeout(poll,650)
    }
    poll()
    return ()=>{stopped=true}
  },[])
  useEffect(()=>{
    if(!pending||!data||retrying.current)return
    if(data.messages.some(m=>m.rid===pending.rid)){
      localStorage.removeItem('outbox')
      if(localStorage.getItem('draft/'+pending.sid)===pending.body)localStorage.removeItem('draft/'+pending.sid)
      enqueue(null)
      return
    }
    retrying.current=true
    api('send',{sid:pending.sid,body:pending.body},pending.rid).then(r=>{
      if(r.status==='error'){
        localStorage.removeItem('outbox')
        enqueue(null)
        warn('Сообщение не принято. Проверьте текст.')
      }
    }).catch(()=>disconnect(true)).finally(()=>{retrying.current=false})
  },[data,pending])
  async function call(op,body={}){
    const reply=await api(op,body)
    warn(op==='provider'&&reply.status==='error'?'':notices[reply.status]||'')
    await refresh()
    return reply
  }
  function open(id){
    localStorage.setItem('chat',id)
    switchTo(id)
    go(0)
  }
  if(!data)return html`<div class="empty"><h2>EMRG</h2>${offline?'Восстанавливаем соединение…':'Открываем рабочее пространство…'}</div>`
  const app={data,call,pending,enqueue,offline}
  const chats=[...new Set(['main',...data.messages.map(m=>m.sid),sid])]
  const count=data.cards.filter(c=>['review','waiting','checking','editing'].includes(c.state)).length
  const active=data.active
  const same=back&&back.generation===active.generation&&back.previous===active.previous&&back.bundle===active.bundle
  return html`<div class="shell">
    <aside><div class="brand"><b>e</b> EMRG <small>LIFLEX</small></div>
      ${views.map((v,i)=>html`<button aria-pressed=${tab===i} onClick=${()=>go(i)}>
        <span>${signs[i]}</span>${v}${i===1&&count>0&&html`<em>${count}</em>`}</button>`)}
      <hr/><button onClick=${()=>open(crypto.randomUUID())}>＋ Новый чат</button>
      <div class="threads">${chats.map(id=>html`<button aria-pressed=${sid===id&&tab===0} onClick=${()=>open(id)}>
        ${data.messages.find(m=>m.sid===id)?.body.slice(0,40)||(id==='main'?'Основной чат':'Новый чат')}</button>`)}</div>
      <footer><small>${offline?'◌ Подключение':'● Локальный профиль'}</small>
        <button class="reload" disabled=${offline||data.draining}
          title="Дождаться завершения задач и загрузить текущие файлы Git"
          onClick=${()=>call('reload_source',{generation:active.generation})}>↻ Перечитать код</button>
        <div>v${active.generation} · ${active.bundle.slice(0,9)}</div></footer>
    </aside>
    <main>
      <header><h1>${views[tab]}</h1>
        ${tab===0&&html`<${Model} app=${app} label="Модель чата" scope=${'chat/'+sid}/>`}
        ${tab===1&&html`<div class="line">
          ${active.previous&&html`<button onClick=${()=>same?call('rollback',back).then(()=>confirm(null)):confirm(active)}>
             ${same?'Подтвердить откат на '+back.previous.slice(0,9):'Откатить версию'}</button>`}
          <button disabled=${data.draining||data.jobs.includes('upstream')} onClick=${()=>call('upstream')}>Проверить оригинал</button>
        </div>`}
      </header>
      ${(offline||data.draining||data.jobs.length>0)&&html`<div class="banner">
        ${offline?'Восстанавливаем соединение…':data.draining?'Ожидаем завершения задач':'В работе'} · ${data.jobs.join(', ')}</div>`}
      ${error&&html`<div class="banner fail" role="alert">${error}</div>`}
      ${tab===1&&data.schedule&&html`<div class="banner line">
        Ежедневный цикл · ${data.schedule.paths.join(', ')} · ${new Date(data.schedule.due*1000).toLocaleString('ru')}
        <button onClick=${()=>call('unschedule')}>Выключить расписание</button></div>`}
      ${tab===1&&data.errors.length>0&&html`<div class="banner">${data.errors.at(-1)}</div>`}
      ${tab===0?html`<${Chat} app=${app} key=${sid} sid=${sid} go=${go}/>`:
        html`<div key="panels" class="scroll"><${[null,Changes,Providers,Modules][tab]} app=${app}/></div>`}
    </main>
  </div>`
}
render(html`<${App}/>`,document.getElementById('root'))
