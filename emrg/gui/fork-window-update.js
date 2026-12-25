// A renderer is replaceable only at a verified, idle controller generation.
// Nothing in these local operations is forwarded to the model or the daemon.
function createWindowUpdate({snapshot, version, build, install, clock=Date.now}) {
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
      const bundle=await idle(generation)
      if(!bundle) return {status:'busy'}
      const current=await version(bundle)
      if(!current.changed) return {status:'stale'}
      if(target?.id!==current.id || target.generation!==generation) {
        target=null
        const assets=await build(current.restart)
        if((await version(bundle)).id!==current.id) return {status:'stale'}
        target={...current,generation,bundle,assets}
      }
      return {status:'ready',id:target.id}
    } catch {
      failedUntil=clock()+15000
      return {status:'failed'}
    } finally { preparing=false }
  }
  async function apply({id,generation,state}) {
    if(preparing || switching || !target || target.id!==id ||
       target.generation!==generation || state?.format!==1) return {status:'stale'}
    switching=true
    const next=target
    target=null
    try {
      if(await idle(generation)!==next.bundle || (await version(next.bundle)).id!==id ||
         await idle(generation)!==next.bundle) return {status:'busy'}
      install(next,state)
      return {status:'ok'}
    } catch {
      failedUntil=clock()+15000
      return {status:'failed'}
    } finally { switching=false }
  }
  return {prepare,apply}
}

module.exports={createWindowUpdate}
