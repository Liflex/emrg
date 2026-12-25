const fs=require('node:fs')
const path=require('node:path')
const {promisify}=require('node:util')
const exec=promisify(require('node:child_process').execFile)
const {windowRevision,guardWindow}=require('./fork-client')
const {createWindowUpdate}=require('./fork-window-update')

// Only the verified top-level Liflex frame may talk to this object.
async function sourceWindow({app,safeStorage,persist,repo,dir,getWindow,request,build,serve}) {
  const file=path.join(dir,'window-handoff.bin')
  async function verifiedRevision(bundle){
    const git=(...args)=>exec('git',args,{cwd:repo,windowsHide:true,timeout:10000})
    if((await git('rev-parse','HEAD')).stdout.trim()!==bundle ||
       (await git('status','--porcelain','--','emrg/gui')).stdout) throw Error('Uncommitted UI')
    return windowRevision(__dirname)
  }
  const lock=(op,{generation,bundle},ticket,expires)=>request(op,{desktop:true,generation,bundle,ticket,expires})
  const release=(next,ticket)=>lock('window_release',next,ticket)
  const host=await windowRevision(__dirname,true)
  let loaded=await windowRevision(__dirname)
  let assets=await build()
  if(loaded!==await windowRevision(__dirname)) throw Error('Source changed during startup')
  serve(()=>assets)
  let guard=guardWindow(request,loaded,()=>windowRevision(__dirname))
  let transfer=null, previous=null, timer, blocked=null, restarting=false
  if(fs.existsSync(file)){
    let saved
    try {
      saved=JSON.parse(safeStorage.decryptString(fs.readFileSync(file)))
      if(saved.repo!==repo || saved.state?.format!==1 || !saved.ticket) throw Error('Invalid handoff')
    } catch {
      fs.renameSync(file,file+'.invalid-'+Date.now())
      require('electron').dialog.showErrorBox('EMRG','Не удалось восстановить состояние окна. Зашифрованная копия сохранена в профиле.')
    }
    if(saved?.repo===repo && fs.existsSync(file)){
      const live=await request('snapshot',{desktop:true})
      if(live.active?.generation!==saved.generation || live.active.bundle!==saved.bundle ||
          saved.id!==loaded || await verifiedRevision(saved.bundle)!==loaded){
        fs.renameSync(file,file+'.interrupted-'+Date.now())
        await release(saved,saved.ticket)
        throw Error('Версия изменилась во время запуска. Копия черновиков сохранена в профиле.')
      }
      transfer=saved
    }
  }

  async function acknowledge(ticket){
    if(!transfer || !ticket || ticket!==transfer.ticket) return {status:'stale'}
    const saved=transfer
    clearTimeout(timer)
    const result=await release(saved,ticket)
    if(result.status!=='ok' && result.status!=='stale') return {status:'busy'}
    transfer=null
    previous=null
    if(fs.existsSync(file)) fs.unlinkSync(file)
    return {status:'ok'}
  }
  function recover(){
    if(!previous) return
    blocked=loaded
    ;({assets,loaded,guard}=previous)
    previous=null
    getWindow()?.webContents.reloadIgnoringCache()
  }
  const updater=createWindowUpdate({
    snapshot:()=>request('snapshot',{desktop:true}),
    reserve:(next,end)=>lock('window_reserve',next,undefined,end),
    release,
    async version(bundle){
      const id=await verifiedRevision(bundle)
      if(id===blocked) throw Error('Failed renderer startup')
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
    install(next,state,ticket){
      const saved={repo,state,ticket,id:next.id,generation:next.generation,bundle:next.bundle}
      persist()
      const win=getWindow()
      if(!win || win.isDestroyed()) throw Error('Window closed')
      if(next.restart){
        if(!safeStorage.isEncryptionAvailable()) throw Error('No local encryption')
        const bytes=safeStorage.encryptString(JSON.stringify(saved))
        const temporary=file+'.'+ticket
        try {
          fs.writeFileSync(temporary,bytes,{flag:'wx',flush:true})
          fs.renameSync(temporary,file)
        } finally { if(fs.existsSync(temporary)) fs.unlinkSync(temporary) }
        try { app.relaunch() } catch(error) { fs.unlinkSync(file); throw error }
        restarting=true
        setImmediate(()=>app.quit())
        return
      }
      previous={assets,loaded,guard}
      transfer=saved
      assets=next.assets
      loaded=next.id
      guard=guardWindow(request,loaded,()=>windowRevision(__dirname))
      timer=setTimeout(recover,30000)
      setImmediate(()=>{if(!win.isDestroyed()) win.webContents.reloadIgnoringCache()})
    }
  })
  let changedGeneration=null
  return async (op,payload,rid)=>{
    if(op==='window_state') return {status:'ok',state:transfer?.state,ticket:transfer?.ticket}
    if(op==='window_ready') return acknowledge(payload.ticket)
    if(op==='window_prepare' || op==='window_apply'){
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
