const fs=require('node:fs')
const path=require('node:path')
const {promisify}=require('node:util')
const exec=promisify(require('node:child_process').execFile)
const {windowRevision,guardWindow}=require('./fork-client')
const {createWindowUpdate}=require('./fork-window-update')

// Only the verified top-level Liflex frame may talk to this object.
async function sourceWindow({app,safeStorage,persist,repo,dir,getWindow,request,build,serve,notifyUpdate}) {
  const file=path.join(dir,'window-handoff.bin')
  const git=(...args)=>exec('git',args,{cwd:repo,windowsHide:true,timeout:10000})
  async function verifiedRevision(bundle){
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
      if(saved.repo!==repo || saved.state?.format!==1) throw Error('Invalid handoff')
    } catch {
      fs.renameSync(file,file+'.invalid-'+Date.now())
      require('electron').dialog.showErrorBox('EMRG','Не удалось восстановить состояние окна. Зашифрованная копия сохранена в профиле.')
    }
    if(saved?.repo===repo && fs.existsSync(file)){
      const live=await request('snapshot',{desktop:true})
      const {bundle,generation}=live.active||{}
      // Older local builds wrote only repo and state. They convey no approval.
      const legacy=!saved.ticket && !saved.id && !saved.bundle
      if(!bundle || (!legacy && (generation!==saved.generation || bundle!==saved.bundle ||
          saved.id!==loaded)) || (await verifiedRevision(bundle).catch(()=>null))!==loaded){
        fs.renameSync(file,file+'.interrupted-'+Date.now())
        if(saved.ticket) await release(saved,saved.ticket)
        throw Error('Версия изменилась во время запуска. Копия черновиков сохранена в профиле.')
      }
      if(legacy || (await lock('window_validate',saved,saved.ticket)).status!=='ok'){
        const lease=await lock('window_reserve',live.active,undefined,Date.now()+8000)
        if(lease.status!=='ok') throw Error('EMRG занят. Черновики сохранены для следующего запуска.')
        Object.assign(saved,{bundle,generation,id:loaded,ticket:lease.ticket})
      }
      transfer=saved
      timer=setTimeout(recover,45000)
    }
  }

  // The host (not the page) verifies the live commit. Never report success
  // on a cold open, recovery to old assets, rollback or expired reservation.
  let seenGeneration
  async function confirmUpdate(generation,id,bundle){
    const snapshot=async()=> (await request('snapshot',{desktop:true})).active
    const active=await snapshot()
    if(!active || active.generation!==generation || active.phase!=='running' ||
       (bundle && active.bundle!==bundle) || id!==loaded || !active.previous ||
       active.previous===active.bundle || ![active.previous,active.bundle].every(v=>/^[a-f0-9]{40}$/.test(v))) return
    await git('merge-base','--is-ancestor',active.previous,active.bundle)
    if(await verifiedRevision(active.bundle)!==id) return
    const latest=await snapshot()
    const win=getWindow()
    if(latest?.generation===generation && latest.bundle===active.bundle && latest.phase==='running' &&
       !transfer && !restarting && id===loaded && win && !win.isDestroyed()) await notifyUpdate(win,active)
  }
  async function acknowledge(ticket){
    if(!transfer || !ticket || ticket!==transfer.ticket) return {status:'stale'}
    const saved=transfer
    const result=await release(saved,ticket)
    if(result.status!=='ok' || saved!==transfer) return {status:'busy'}
    clearTimeout(timer)
    transfer=null
    previous=null
    if(fs.existsSync(file)) fs.unlinkSync(file)
    seenGeneration=saved.generation
    void confirmUpdate(saved.generation,saved.id,saved.bundle).catch(()=>{})
    return {status:'ok'}
  }
  function recover(){
    if(!transfer)return
    if(previous){
      blocked=loaded
      ;({assets,loaded,guard}=previous)
      previous=null
      timer=setTimeout(recover,30000)
      getWindow()?.webContents.reloadIgnoringCache()
      return
    }
    const saved=transfer
    const backup=file+'.unconfirmed-'+Date.now()
    try {
      if(fs.existsSync(file)) fs.renameSync(file,backup)
      else fs.writeFileSync(backup,safeStorage.encryptString(JSON.stringify(saved)),{flag:'wx'})
    } finally {
      transfer=null
      void release(saved,saved.ticket)
    }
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
      if(!persist()) throw Error('Could not persist session selection')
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
      const generation=reply.active?.generation??reply.generation
      changedGeneration=reply.sourceChanged?generation:null
      if(!transfer && !restarting && !reply.sourceChanged && Number.isInteger(generation)){
        if(seenGeneration!==undefined && generation>seenGeneration)
          void confirmUpdate(generation,loaded).catch(()=>{})
        seenGeneration=generation
      }
    }
    return reply
  }
}

module.exports={sourceWindow}
