const {app, BrowserWindow, ipcMain, session} = require('electron')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const fs = require('node:fs')
const {spawn} = require('node:child_process')
const {connect} = require('./fork-client')

const rootArg = process.argv.slice(1).find(p=>path.isAbsolute(p) && fs.existsSync(path.join(p,'install.json')))
const root = path.resolve(rootArg || path.join(process.env.LOCALAPPDATA,'EMRG Liflex'))
const page = path.join(__dirname,'renderer','dist','fork.html')
fs.mkdirSync(path.join(root,'window'),{recursive:true})
app.setPath('userData',path.join(root,'window'))
app.commandLine.appendSwitch('disable-background-networking')
app.commandLine.appendSwitch('disable-component-update')
let win
if (!rootArg){
  const cfg = JSON.parse(fs.readFileSync(path.join(root,'install.json'),'utf8'))
  spawn(cfg.python,['-I','-B',path.join(root,'launch.py'),'gui'],{detached:true,windowsHide:true,stdio:'ignore'}).unref()
  app.quit()
} else if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance',()=>{
    if(win){win.restore();win.show();win.focus()}
  })
  app.on('window-all-closed',()=>app.quit())
  app.whenReady().then(()=>{
    const request = connect(root)
    const s = session.defaultSession
    s.setPermissionRequestHandler((_w,_p,reply)=>reply(false))
    s.webRequest.onBeforeRequest({urls:['http://*/*','https://*/*','ws://*/*','wss://*/*']},
      (_details,reply)=>reply({cancel:true}))
    win=new BrowserWindow({width:1180,height:800,minWidth:780,minHeight:560,
      backgroundColor:'#f7f8f6',autoHideMenuBar:true,title:'EMRG Liflex',
      webPreferences:{contextIsolation:true,sandbox:true,nodeIntegration:false,
        preload:path.join(__dirname,'fork-preload.js')}})
    win.webContents.setWindowOpenHandler(()=>({action:'deny'}))
    win.webContents.on('will-navigate',event=>event.preventDefault())
    ipcMain.handle('liflex',(event,op,payload,rid)=>{
      if(event.senderFrame!==win.webContents.mainFrame || event.senderFrame.url!==pathToFileURL(page).href)
        return {status:'denied'}
      return request(op,payload,rid)
    })
    win.loadFile(page)
  })
}
