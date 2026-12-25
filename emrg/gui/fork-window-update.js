// A renderer is replaceable only at a verified, idle controller generation.
async function within(promise,ms){
  let timer
  try {
    return await Promise.race([promise,new Promise((_,reject)=>{
      timer=setTimeout(()=>reject(Error('Window update timed out')),Math.max(0,ms))
    })])
  } finally { clearTimeout(timer) }
}

function createWindowUpdate({snapshot, version, build, reserve, release, install, clock=Date.now}) {
  let target, preparing=false, switching=false, failedUntil=0
  async function idle(generation) {
    const s=await snapshot()
    return s.status==='ok' && s.active?.phase==='running' &&
      s.active.generation===generation && !s.draining && s.jobs.length===0 ? s.active.bundle : null
  }
  async function prepare(generation) {
    if(preparing || switching || !Number.isInteger(generation)) return {status:'busy'}
    if(clock()<failedUntil) return {status:'failed'}
    preparing=true
    try {
      const bundle=await within(idle(generation),8000)
      if(!bundle) return {status:'busy'}
      const current=await within(version(bundle),10000)
      if(!current.changed) return {status:'stale'}
      if(target?.id!==current.id || target.generation!==generation) {
        target=null
        const assets=await within(build(current.restart),90000)
        if((await within(version(bundle),10000)).id!==current.id) return {status:'stale'}
        target={...current,generation,bundle,assets}
      }
      return {status:'ready',id:target.id}
    } catch {
      failedUntil=clock()+15000
      return {status:'failed'}
    } finally { preparing=false }
  }
  async function apply({id,generation,state,expires}) {
    if(preparing || switching || !target || target.id!==id || !Number.isFinite(expires) ||
       target.generation!==generation || state?.format!==1) return {status:'stale'}
    const end=Math.min(expires,clock()+8000)
    if(end<=clock())return {status:'stale'}
    switching=true
    const next=target
    target=null
    let ticket
    try {
      if(await within(idle(generation),end-clock())!==next.bundle || clock()>=end) return {status:'busy'}
      const pending=reserve(next,end)
      let locked
      try { locked=await within(pending,end-clock()) }
      catch(error){
        void pending.then(late=>late?.ticket && release(next,late.ticket)).catch(()=>{})
        throw error
      }
      if(locked.status!=='ok') return {status:'busy'}
      ticket=locked.ticket
      // Check files under the controller's idle reservation. No asynchronous gap
      // between the last check and install, even if a bridge result arrives late.
      if(clock()>=end || (await within(version(next.bundle),end-clock())).id!==id ||
         clock()>=end) return {status:'busy'}
      install(next,state,ticket)
      ticket=null // the restored page releases it after initialization
      return {status:'ok'}
    } catch {
      failedUntil=clock()+15000
      return {status:'failed'}
    } finally {
      switching=false
      if(ticket) void release(next,ticket).catch(()=>{}) // controller expiry is the backstop
    }
  }
  return {prepare,apply}
}

module.exports={createWindowUpdate}
