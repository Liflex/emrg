const { spawn } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const readline = require('node:readline')

function envelope(op, payload, rid) {
  return {...payload, op, rid}
}

function connect(root) {
  const {python,launcher} = JSON.parse(fs.readFileSync(path.join(root, 'install.json'), 'utf8'))
  const child = spawn(python, ['-I', '-B', launcher||path.join(root,'launch.py'), 'bridge', root],
    {cwd: root, windowsHide:true, stdio:['pipe','pipe','ignore']})
  const pending = []
  readline.createInterface({input:child.stdout}).on('line', line => {
    const resolve = pending.shift()
    if (!resolve) return
    try { resolve(JSON.parse(line)) } catch { resolve({status:'error'}) }
  })
  let closed = false
  function abort() {
    closed = true
    for (const resolve of pending.splice(0)) resolve({status:'offline'})
  }
  child.on('close', abort)
  child.on('error', abort)
  child.stdin.on('error',abort)
  return function forkRequest(op, payload, rid) {
    return new Promise(resolve => {
      if (closed) return resolve({status:'offline'})
      pending.push(resolve)
      child.stdin.write(JSON.stringify(envelope(op,payload,rid))+'\n')
    })
  }
}
module.exports = {connect,envelope}
