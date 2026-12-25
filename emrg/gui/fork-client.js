const { spawn } = require('node:child_process')
const { createHash } = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')
const readline = require('node:readline')

function envelope(op, payload, rid) {
  return {...payload, op, rid}
}

// Include the Electron entry points and source renderer, never build output or dependencies.
async function windowRevision(root,hostOnly=false) {
  const hash = createHash('sha256')
  async function visit(dir) {
    const folder = path.join(root, dir)
    const entries = await fs.promises.readdir(folder, {withFileTypes:true})
    for (const entry of entries.sort((a,b)=>a.name.localeCompare(b.name))) {
      const file = path.join(dir,entry.name)
      // Vite's root is renderer/src. Vitest rewrites this cache on every run.
      if (entry.isDirectory() && file === path.join('renderer','src','node_modules','.vite')) continue
      if (entry.isDirectory()) {
        if (dir === '' ? !hostOnly && file === 'renderer' :
            dir === 'renderer' ? ['src','public','css'].includes(entry.name) : true) await visit(file)
      } else if (entry.isFile()) {
        const data = await fs.promises.readFile(path.join(root,file))
        hash.update(JSON.stringify([file,data.length])).update(data)
      }
    }
  }
  await visit('')
  return hash.digest('hex')
}

function connect(root, spawnChild=spawn, now=Date.now) {
  const {python,launcher} = JSON.parse(fs.readFileSync(path.join(root, 'install.json'), 'utf8'))
  let current, retryAt=0
  function open() {
    const pending = []
    const child = spawnChild(python, ['-I', '-B', launcher||path.join(root,'launch.py'), 'bridge', root],
      {cwd: root, windowsHide:true, stdio:['pipe','pipe','ignore']})
    const bridge = {child, pending}
    current = bridge
    function abort() {
      if(current !== bridge) return
      current = undefined
      retryAt = now()+1000
      // A decision may have reached the controller. Never replay it on another pipe.
      for (const resolve of pending.splice(0)) resolve({status:'offline'})
      child.stdin.destroy()
    }
    bridge.abort=abort
    child.on('close',abort)
    child.on('error',abort)
    child.stdin.on('error',abort)
    child.stdout.on('error',abort)
    readline.createInterface({input:child.stdout}).on('error',abort).on('line', line => {
      const resolve = pending.shift()
      if (!resolve) return
      try { resolve(JSON.parse(line)) } catch { resolve({status:'error'}) }
    })
    return bridge
  }
  return function forkRequest(op, payload, rid) {
    return new Promise(resolve => {
      if (!current && now()<retryAt) return resolve({status:'offline'})
      const message = JSON.stringify(envelope(op,payload,rid))+'\n'
      const bridge = current || open()
      const timer=setTimeout(bridge.abort,12000)
      bridge.pending.push(reply=>{clearTimeout(timer);resolve(reply)})
      bridge.child.stdin.write(message)
    })
  }
}
// A window may outlive multiple controllers. Pin writes to the verified generation.
function guardWindow(request, loaded, revision) {
  let checked, matching = false
  return async (op, payload, rid) => {
    const read = op==='snapshot' || op==='badge'
    if(!read && !matching) return {status:checked===undefined?'reconnecting':'reopen'}
    const reply = await request(op,{...payload,desktop:true,window_generation:checked},rid)
    if(read && reply.status==='ok'){
      const generation = reply.active?.generation ?? reply.generation
      if(!Number.isInteger(generation)) return {status:'reconnecting'}
      if(generation!==checked){
        matching = false
        const current = loaded ? await revision().catch(()=>null) : null
        if(checked!==undefined && generation<checked) return {status:'stale'}
        if(loaded && !current) return {status:'reconnecting'}
        matching = current===loaded
        checked = generation
      }
      reply.windowVersion = loaded?.slice(0,9)
      reply.sourceChanged = !matching
    }
    return reply
  }
}

// Keep the empty preference intact so the next launch follows the system again.
function usesRussian(lang, systemLocale) {
  return lang === '' ? /^ru(?:[-_]|$)/i.test(systemLocale) : lang === 'ru'
}

module.exports = {connect,envelope,windowRevision,guardWindow,usesRussian}
