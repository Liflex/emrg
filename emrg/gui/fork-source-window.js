const fs=require('node:fs')
const path=require('node:path')
const {promisify}=require('node:util')
const exec=promisify(require('node:child_process').execFile)
const {windowRevision,guardWindow}=require('./fork-client')
const {createWindowUpdate}=require('./fork-window-update')

// Only the verified top-level Liflex frame may talk to this object.
async function sourceWindow({app,safeStorage,repo,dir,getWindow,request,build,serve}) {
  const file=path.join(dir,'window-handoff.bin')
  const host=await windowRevision(__dirname,true)
  let loaded=await windowRevision(__dirname)
  let assets=await build()
  if(loaded!==await windowRevision(__dirname)) throw Error('Source changed during startup')
  serve(()=>assets)
  let guard=guardWindow(request,loaded,()=>windowRevision(__dirname))
  let transfer=null, previous=null, timer, blocked=false, restarting=false
  if(fs.existsSync(file)){
    const saved=JSON.parse(safeStorage.decryptString(fs.readFileSync(file)))
    if(saved.repo!==repo || saved.state?.format!==1) throw Error('Unexpected EMRG window state')
    transfer=saved.state
  }

  function acknowledge(){
    if(!transfer) return
    clearTimeout(timer)
    transfer=null
    previous=null
    if(fs.existsSync(file)) fs.unlinkSync(file)
  }
  function recover(){
    if(!previous) return
    ;({assets,loaded,guard}=previous)
    previous=null
    blocked=true
    getWindow()?.webContents.reloadIgnoringCache()
  }
  const updater=createWindowUpdate({
    snapshot:()=>request('snapshot',{desktop:true}),
    async version(bundle){
      const git=(...args)=>exec('git',args,{cwd:repo,windowsHide:true,timeout:10000})
      if((await git('rev-parse','HEAD')).stdout.trim()!==bundle ||
        (await git('status','--porcelain','--','emrg/gui')).stdout) throw Error('Uncommitted UI')
      const id=await windowRevision(__dirname)
      return {id,changed:id!==loaded,restart:host!==await windowRevision(__dirname,true)}
    },
    async build(restart){
      if(restart){
        for(const name of ['fork-main.js','main.js','preload.js','fork-client.js','fork-window-update.js','fork-source-window.js']){
          await exec(process.execPath,['--check',path.join(__dirname,name)],{
            env:{...process.env,ELECTRON_RUN_AS_NODE:'1'},windowsHide:true,timeout:10000})
        }
      }
      return build()
    },
    install(next,state){
      const win=getWindow()
      if(!win || win.isDestroyed()) throw Error('Window closed')
      if(next.restart){
        if(!safeStorage.isEncryptionAvailable()) throw Error('No local encryption')
        const bytes=safeStorage.encryptString(JSON.stringify({repo,state}))
        fs.writeFileSync(file,bytes,{flag:'wx'})
        try { app.relaunch() } catch(error) { fs.unlinkSync(file); throw error }
        restarting=true
        setImmediate(()=>app.quit())
        return
      }
      previous={assets,loaded,guard}
      transfer=state
      assets=next.assets
      loaded=next.id
      guard=guardWindow(request,loaded,()=>windowRevision(__dirname))
      timer=setTimeout(recover,30000)
      setImmediate(()=>{if(!win.isDestroyed()) win.webContents.reloadIgnoringCache()})
    }
  })
  let changedGeneration=null
  return async (op,payload,rid)=>{
    if(op==='window_state') return {status:'ok',state:transfer}
    if(op==='window_ready'){acknowledge();return {status:'ok'}}
    if(op==='window_prepare' || op==='window_apply'){
      if(blocked) return {status:'failed'}
      if(transfer || restarting || changedGeneration!==payload?.generation) return {status:'busy'}
      return op==='window_prepare'?updater.prepare(changedGeneration):updater.apply(payload)
    }
    const read=op==='snapshot'||op==='badge'
    if(!read && (transfer || restarting)) return {status:'busy'}
    const reply=await guard(op,payload,rid)
    if(read && reply.status==='ok'){
      changedGeneration=reply.sourceChanged?(reply.active?.generation??reply.generation):null
    }
    return reply
  }
}

module.exports={sourceWindow}
