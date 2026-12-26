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
      const allowed=new Set(['badge','snapshot','notes','model_state','provider','codex_check','select','remove_rule','module','improve','unschedule','upstream','upstream_daily',
        'decide','comment','rollback','reload_source'])
      if(cfg.source) for(const op of ['window_state','window_ready','window_prepare','window_apply']) allowed.add(op)
      ipcMain.handle('liflex',(event,op,payload,rid)=>{
        if(event.senderFrame!==getWindow()?.webContents.mainFrame || event.senderFrame.url!==page ||
            !allowed.has(op)) return {status:'denied'}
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
