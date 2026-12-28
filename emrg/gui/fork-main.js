const {app, ipcMain, session, protocol, nativeTheme, dialog, safeStorage} = require('electron')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const fs = require('node:fs')
const {spawn, fork} = require('node:child_process')
const {connect, guardWindow, usesRussian} = require('./fork-client')

const rootArg = process.argv.slice(1).find(p=>path.isAbsolute(p) && fs.existsSync(path.join(p,'install.json')))
const root = path.resolve(rootArg || path.join(process.env.LOCALAPPDATA,'EMRG Liflex'))
const cfg = JSON.parse(fs.readFileSync(path.join(root,'install.json'),'utf8'))
const local = path.join(root,'local')
const windowDir = path.join(root,'window')
fs.mkdirSync(windowDir,{recursive:true})
app.setPath('userData',windowDir)
app.commandLine.appendSwitch('disable-background-networking')
app.commandLine.appendSwitch('disable-component-update')
nativeTheme.themeSource = 'dark'
process.env.EMRG_FORK_HOME = local

// Serve the original TSX and assets entirely in memory. No dev server or output tree.
async function sourceRenderer() {
  const renderer = path.join(__dirname,'renderer')
  const assets = await new Promise((resolve,reject)=>{
    const child = fork(path.join(renderer,'source.mjs'),[],{
      execPath:cfg.node || 'node.exe', cwd:renderer, serialization:'advanced',
      windowsHide:true, stdio:['ignore','ignore','pipe','ipc']
    })
    const timeout=setTimeout(()=>{child.kill();reject(Error('Renderer build timed out'))},60000)
    child.once('close',()=>clearTimeout(timeout))
    let reason = ''
    child.stderr.on('data', chunk=>{ reason=(reason+chunk).slice(-2000) })
    child.once('error',reject)
    child.once('message',resolve)
    child.once('close',()=>reject(new Error(reason || 'Unable to load EMRG renderer')))
  })
  if(!(assets instanceof Map) || !assets.has('index.html')) throw Error('Invalid renderer assets')
  return assets
}

function serve(current) {
  const types = {'.html':'text/html; charset=utf-8','.css':'text/css','.js':'text/javascript',
    '.svg':'image/svg+xml','.woff2':'font/woff2','.png':'image/png','.wasm':'application/wasm'}
  protocol.handle('liflex',request=>{
    const assets = current()
    const url = new URL(request.url)
    const file = url.pathname.slice(1)
    if(url.host!=='app' || !assets.has(file)) return new Response(null,{status:404})
    return new Response(assets.get(file),{headers:{
      'content-type':types[path.extname(file)] || 'application/octet-stream',
      'cache-control':'no-store'
    }})
  })
}

function personaRevocation(payload) {
  return payload.action === 'configure' && payload.enabled === false &&
    ['persona', 'knowledge'].includes(payload.topic === undefined ? 'persona' : payload.topic) &&
    !Object.hasOwn(payload, 'retriever') && !Object.hasOwn(payload, 'store')
}

async function personaDecision(panel, payload, lang) {
  const {action, sid, document} = payload
  const topic = payload.topic === undefined ? 'persona' : payload.topic
  if (!['persona', 'knowledge'].includes(topic)) return {status:'invalid'}
  const knowledge = topic === 'knowledge'
  const t = (ru, en, zh) => lang === 'ru' ? ru : lang === 'zh' ? zh : en
  const onOff = value => value ? t('включено','on','开启') : t('выключено','off','关闭')
  const value = input => input == null ? t('Нет','None','无') :
    (typeof input === 'string' ? input : JSON.stringify(input, null, 2))
      .replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]/g,
        character => '\\u' + character.charCodeAt(0).toString(16).padStart(4, '0'))
  const date = seconds => {
    if (typeof seconds !== 'number') return seconds
    const time = new Date(seconds * 1000)
    return Number.isFinite(time.getTime()) ? time.toISOString() : seconds
  }
  const status = await panel('persona', {action:'status', sid})
  if (status.status !== 'ok') return {status:status.status}
  const projectScoped = status.project && (action === 'configure' ? !knowledge || payload.enabled === true :
    knowledge || document === 'PROJECT')
  const scope = projectScoped ? t('Текущий проект','Current project','当前项目') :
    t('Вся установка','Installation','整个安装')
  const lines = [t('Область','Scope','范围') + ' · ' + scope]
  const change = (name, from, to) => lines.push(`${name}\n${value(from)} → ${value(to)}`)

  if (action === 'configure') {
    const settings = knowledge ? status.knowledge : status.settings
    if (!settings) return {status:'invalid'}
    if (knowledge && settings.status !== 'ok') return {status:settings.status}
    if (settings.generation !== payload.expected_generation) return {status:'stale'}
    if (payload.enabled === true) {
      const {recipient} = status
      if (!recipient || ['provider','model','kind','binding'].some(key => recipient[key] !== payload.recipient?.[key]) ||
          knowledge && status.settings.generation !== payload.expected_persona_generation) return {status:'stale'}
      lines.push(t('Модель','Model','模型') + ' · ' + value(recipient.provider) + ' / ' + value(recipient.model))
    }
    if (knowledge) {
      if (Object.hasOwn(payload, 'store')) {
        if (Object.hasOwn(payload, 'enabled') || Object.hasOwn(payload, 'retriever')) return {status:'invalid'}
        change(t('Перенести локальные знания','Move local knowledge','迁移本地知识'), settings.store, payload.store)
      } else {
        if (typeof payload.enabled !== 'boolean' && typeof payload.retriever !== 'string')
          return {status:'invalid'}
        if (Object.hasOwn(payload, 'enabled'))
          change(t('Доступ модели к знаниям','Model access to knowledge','模型对知识的访问'),
            onOff(settings.enabled), onOff(payload.enabled))
        if (Object.hasOwn(payload, 'retriever'))
          change(t('Поиск по знаниям','Knowledge search','知识检索'), settings.retriever, payload.retriever)
      }
    } else {
      if (payload.enabled !== true) return {status:'invalid'}
      change(t('Контекст личности','Persona context','人格上下文'), onOff(settings.enabled), onOff(true))
      change(t('Правки по предложению модели','Model-proposed edits','模型建议的修改'),
        onOff(settings.self_edit), onOff(payload.self_edit === true))
      lines.push(t('Модель получит краткий контекст личности в разрешённых ходах. Доступ к знаниям настраивается отдельно.',
        'The model receives compact persona context in authorized turns. Knowledge access is configured separately.',
        '模型会在已授权的对话轮次接收简短人格上下文。知识访问另行设置。'))
      lines.push(t('Ваши сообщения из личных ходов сохраняются в чате и могут передаваться следующей выбранной модели. Текст личного ответа остаётся в исходном окне и не сохраняется в истории.',
        'Your messages from private turns stay in chat history and may be sent to a different model you select. The private reply stays in the original window and its text is excluded from chat history.',
        '您在私密轮次发送的消息会保留在聊天记录中，也可能发送给您之后选择的模型。私密回复仅显示在原窗口，正文不会写入聊天记录。'))
      if (status.knowledge?.enabled) lines.push(t('После этого решения доступ модели к знаниям потребует нового разрешения.',
        'The model will need fresh knowledge permission after this decision.', '此决定生效后，模型需要重新申请知识访问权限。'))
    }
  } else {
    if (knowledge && (action === 'revert' || action === 'erase' && typeof payload.id !== 'string'))
      return {status:'invalid'}
    const query = knowledge ? (payload.id ? {action:'get', id:payload.id} : {action:'list'}) :
      {action:'get', document}
    const current = await panel('persona', {...query, topic, sid})
    if (current.status !== 'ok') return {status:current.status}
    const before = knowledge ? current.record : current.document
    if (current.snapshot !== payload.expected_snapshot ||
        (before && before.revision !== payload.expected_revision)) return {status:'stale'}
    if (Object.hasOwn(payload, 'expected_external') && before?.external_revision !== payload.expected_external)
      return {status:'stale'}
    if (knowledge) {
      if (action === 'erase') {
        lines.push(t('Удалить запись знаний','Delete knowledge record','删除知识记录'), value(before.subject), value(before.value))
      } else {
        change(t('Тема','Subject','主题'), before?.subject, payload.subject)
        change(t('Значение','Value','值'), before?.value, payload.value)
        for (const [field, label] of [['effective_at',t('Действует с','Effective from','生效时间')],
          ['expires_at',t('Действует до','Expires','过期时间')]]) {
          if (Object.hasOwn(payload, field)) change(label, date(before?.[field]), date(payload[field]))
        }
        if (payload.supersedes) {
          const previous = await panel('persona', {action:'get', id:payload.supersedes, topic, sid})
          if (previous.status !== 'ok') return {status:previous.status}
          if (previous.snapshot !== current.snapshot || previous.record.revision !== payload.supersedes_revision)
            return {status:'stale'}
          lines.push(t('Заменяемая запись','Superseded record','被替代的记录'), value(previous.record.subject),
            value(previous.record.value))
        }
      }
    } else if (action === 'erase') {
      if (typeof payload.expected_erasure !== 'string') return {status:'confirmation_required'}
      const {expected_snapshot, expected_revision, expected_external} = payload
      const preview = await panel('persona', {action:'get', preview:'erase', document, sid,
        expected_snapshot, expected_revision, ...(expected_external === undefined ? {} : {expected_external})})
      if (preview.status !== 'ok') return {status:preview.status}
      if (preview.snapshot !== expected_snapshot || preview.erasure !== payload.expected_erasure)
        return {status:'stale'}
      const affected = preview.affected
      if (!Array.isArray(affected) || !affected.some(row=>row.document === document)) return {status:'invalid'}
      lines.push(t('Будут удалены следующие редакции','Revisions that will be erased','将清除以下修订'))
      for (const row of affected) {
        const editions = row.document === document
          ? t('Все редакции','All revisions','所有修订') + ` (${row.revisions.length})`
          : row.revisions.join('\n')
        const current = row.removes_current
          ? t('Текущая редакция будет удалена','The current revision will be erased','当前修订将被清除')
          : t('Текущая редакция сохраняется','The current revision will be kept','当前修订将保留')
        lines.push(`${row.document}\n${current}\n${editions}`)
      }
    } else {
      let next = payload.text
      if (action === 'revert') {
        const history = await panel('persona', {action:'history', document, sid,
          revision:payload.target_revision, expected_snapshot:payload.expected_snapshot})
        if (history.status !== 'ok') return {status:history.status}
        if (history.snapshot !== current.snapshot) return {status:'stale'}
        next = history.entry.text
      } else if (Object.hasOwn(payload, 'expected_external')) {
        next = payload.accept ? before.external_text : before.text
      }
      lines.push(document, t('Сейчас','Current text','当前文本'), value(before.text),
        t('После изменения','New text','新文本'), value(next))
    }
    if (typeof payload.reason === 'string') lines.push(t('Причина','Reason','原因') + ' · ' + value(payload.reason))
  }
  return {status:'ok', detail:lines.join('\n\n'),
    message:t('Подтвердите изменение личных данных','Confirm the personal data change','确认个人数据变更'),
    buttons:[t('Отмена','Cancel','取消'), t('Подтвердить','Confirm','确认')]}
}

if (!rootArg) {
  spawn(cfg.python,['-I','-B',cfg.launcher||path.join(root,'launch.py'),'gui',root],
    {detached:true,windowsHide:true,stdio:'ignore'}).unref()
  app.quit()
} else {
  if(cfg.source) protocol.registerSchemesAsPrivileged([{scheme:'liflex',
    privileges:{standard:true,secure:true,supportFetchAPI:true}}])
  const page = cfg.source ? 'liflex://app/index.html' :
    pathToFileURL(path.join(__dirname,'renderer','dist','index.html')).href
  const prefs = path.join(windowDir,'appearance.json')
  function appearance() {
    try {return {lang:'ru',...JSON.parse(fs.readFileSync(prefs,'utf8'))}}
    catch {return {theme:'dark',lang:'ru'}}
  }
  // A forced Chromium locale would override navigator.language on switching to system.
  const isRussian = () => usesRussian(appearance().lang, app.getLocale())
  const messages = {
    "agent directory not writable": "Нет доступа на запись в папку агента",
    "content must be a string": "Ожидалось текстовое содержимое",
    "daemon not connected": "Нет связи с локальной службой",
    "empty title": "Введите название",
    "invalid agent": "Недопустимый агент",
    "invalid agent name": "Недопустимое имя агента",
    "invalid agent path": "Неверный путь к папке агента",
    "invalid file path": "Неверный путь к файлу",
    "invalid image path": "Неверный путь к изображению",
    "invalid images": "Проверьте прикреплённые изображения",
    "invalid machine_id": "Неверный идентификатор устройства",
    "invalid memory_id": "Неверный идентификатор записи памяти",
    "invalid name": "Недопустимое имя",
    "invalid path": "Неверный путь",
    "invalid rant message": "Проверьте текст отзыва",
    "invalid rant timestamp": "Неверное время отзыва",
    "invalid record_index": "Неверный номер записи",
    "invalid request_id": "Неверный идентификатор запроса",
    "invalid sandbox mode": "Недопустимый режим изоляции",
    "invalid sandbox roots op": "Недопустимое действие с папками",
    "invalid servers": "Проверьте список серверов",
    "invalid session_id": "Неверный идентификатор сеанса",
    "invalid sids": "Проверьте список сеансов",
    "invalid status": "Недопустимое состояние",
    "invalid task name": "Недопустимое название задачи",
    "invalid task type": "Недопустимый тип задачи",
    "invalid template name": "Недопустимое название шаблона",
    "invalid template prompt": "Проверьте текст шаблона",
    "invalid terminal command": "Проверьте команду терминала",
    "invalid text": "Недопустимый текст",
    "the file is gone from disk": "Файл больше не существует",
    "the image is gone from disk": "Изображение больше не существует",
    "protected system agent": "Системный агент защищён от изменений",
    "invalid image data": "Повреждены данные изображения",
    "invalid label": "Недопустимая подпись",
    "invalid mime": "Неверный тип данных",
    "unsupported image type": "Этот формат изображения не поддерживается",
    "invalid file name": "Недопустимое имя файла",
    "no file data reached the main process": "Не удалось получить содержимое файла",
    "no file path for this attachment": "Не указан путь к вложению",
    "not a regular file": "Выберите обычный файл"
  }
  module.exports = {
    page, repo:cfg.repo, appearance, isRussian,
    message(text) {
      if(!isRussian() || typeof text!=='string') return text
      const key=Object.keys(messages).find(k=>text===k || text.startsWith(k+' ') || text.startsWith(k+':'))
      return key ? messages[key]+text.slice(key.length) : text
    },
    save(patch) {
      const current = appearance()
      if(['light','dark','system'].includes(patch.theme)) current.theme=patch.theme
      if(['','en','zh','ru'].includes(patch.lang)) current.lang=patch.lang
      fs.writeFileSync(prefs,JSON.stringify(current))
      return {ok:true}
    },
    async prepare(getWindow, refreshProfile, persist) {
      const s=session.defaultSession
      s.setPermissionRequestHandler((_w,_p,reply)=>reply(false))
      s.webRequest.onBeforeRequest({urls:['http://*/*','https://*/*','ws://*/*','wss://*/*']},
        (_details,reply)=>reply({cancel:true}))
      const request=connect(root)
      let panel
      try {
        panel=cfg.source ? await require('./fork-source-window').sourceWindow({
          app,safeStorage,persist,repo:cfg.repo,dir:windowDir,getWindow,request,build:sourceRenderer,serve,
          notifyUpdate(win,{bundle,generation}){
            const ru=isRussian()
            const version=require('./package.json').version
            const revision=bundle.slice(0,12)
            return dialog.showMessageBox(win,{
              type:'info',title:'EMRG Liflex',
              message:ru ? 'EMRG обновлён до '+version : 'EMRG updated to '+version,
              detail:ru ? 'Ядро и интерфейс готовы. Можно продолжать работу.\nВерсия кода '+revision+' · Запуск №'+generation :
                'Core and interface are ready. You can continue working.\nRevision '+revision+' · Generation '+generation,
              buttons:[ru?'Понятно':'OK']
            })
          }
        }) : guardWindow(request,null)
      } catch(e) {dialog.showErrorBox('EMRG','Не удалось открыть интерфейс. Проверьте исходники и зависимости.\n'+e.message);app.quit();throw e}
      module.exports.canSend = async sid=>{
        const reply = await request('can_send',{sid})
        if(reply.status==='offline') throw new Error('Восстанавливаем связь с EMRG. Повторите отправку.')
        if(reply.status==='needs_model') throw new Error('Выберите модель в разделе «Провайдеры».')
        if(reply.status!=='ok') throw new Error('Обновление EMRG. Повторите после переключения.')
      }
      module.exports.sessionPath = async (cwd,sid)=>{
        const result = await request('session_path',{cwd,sid})
        if(result.status!=='ok') throw new Error('Хранилище сеансов временно недоступно.')
        return result.path
      }
      const allowed=new Set(['badge','snapshot','notes','initiative','persona','feature_log','model_state','provider','codex_check','select','remove_rule','module','improve','unschedule','upstream','upstream_daily',
        'decide','comment','rollback','reload_source'])
      if(cfg.source) for(const op of ['window_state','window_ready','window_prepare','window_apply']) allowed.add(op)
      ipcMain.handle('liflex',async (event,op,payload,rid)=>{
        if(event.senderFrame!==getWindow()?.webContents.mainFrame || event.senderFrame.url!==page ||
            !allowed.has(op)) return {status:'denied'}
        if(op==='persona' && ['edit','revert','erase','configure'].includes(payload?.action)
            && !personaRevocation(payload)){
          const win=getWindow()
          const before=await panel('badge',{})
          if(before.status!=='ok' || !Number.isInteger(before.generation))
            return {status:before.status==='ok'?'stale':before.status}
          const lang = appearance().lang || app.getLocale().split(/[-_]/)[0].toLowerCase()
          const decision=await personaDecision(panel,payload,lang)
          if(decision.status!=='ok') return {status:decision.status}
          const currentWindow = () => win===getWindow() && event.senderFrame===win.webContents.mainFrame &&
            event.senderFrame.url===page
          if(!currentWindow()) return {status:'stale'}
          const {response}=await dialog.showMessageBox(win,{
            type:'question',title:'EMRG Liflex',
            message:decision.message,detail:decision.detail,buttons:decision.buttons,defaultId:0,cancelId:0
          })
          if(response!==1) return {status:'cancelled'}
          if(!currentWindow()) return {status:'stale'}
          payload={...payload,decision_generation:before.generation}
        }
        return panel(op,payload,rid).then(result=>{
          if(op==='select' && result.status==='ok'){
            if(payload.scope==='default') void refreshProfile()
            if(payload.scope.startsWith('chat/')){
              const sid=payload.scope.slice(5)
              getWindow()?.webContents.send('emrg:event',{type:'session_model_set',sid,
                data:{type:'session_model_set',session_id:sid,inherits_global:!!payload.clear,
                  model:payload.clear?'':payload.provider+' / '+payload.model}})
            }
          }
          return result
        })
      })
    }
  }
  require('./main.js')
}
