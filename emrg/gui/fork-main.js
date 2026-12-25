const {app, ipcMain, session, protocol, nativeTheme, dialog, safeStorage} = require('electron')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const fs = require('node:fs')
const {spawn, fork} = require('node:child_process')
const {connect, guardWindow} = require('./fork-client')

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
    try {return JSON.parse(fs.readFileSync(prefs,'utf8'))}
    catch {return {theme:'dark',lang:'en'}}
  }
  module.exports = {
    page, repo:cfg.repo, appearance,
    save(patch) {
      const current = appearance()
      if(['light','dark','system'].includes(patch.theme)) current.theme=patch.theme
      if(['','en','zh'].includes(patch.lang)) current.lang=patch.lang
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
          app,safeStorage,persist,repo:cfg.repo,dir:windowDir,getWindow,request,build:sourceRenderer,serve
        }) : guardWindow(request,null)
      } catch(e) {dialog.showErrorBox('EMRG',e.message);app.quit();throw e}
      module.exports.canSend = async sid=>{
        const reply = await request('can_send',{sid})
        if(reply.status==='offline') throw new Error('Восстанавливаем связь с EMRG. Повторите отправку.')
        if(reply.status==='needs_model') throw new Error('Выберите модель в разделе «Провайдеры».')
        if(reply.status!=='ok') throw new Error('Обновление EMRG. Повторите после переключения.')
      }
      module.exports.sessionPath = async (cwd,sid)=>{
        const result = await request('session_path',{cwd,sid})
        if(result.status!=='ok') throw new Error('Session storage temporarily unavailable')
        return result.path
      }
      const allowed=new Set(['badge','snapshot','provider','select','remove_rule','module','improve','unschedule','upstream','upstream_daily',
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
