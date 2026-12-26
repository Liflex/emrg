const test = require('node:test')
const assert = require('node:assert/strict')
const {envelope} = require('../fork-client')
test('request id and operation cannot be overridden by data', () => {
  assert.deepEqual(envelope('send', {op:'decide',rid:'bad',body:'accept'}, 'a'),
    {op:'send',rid:'a',body:'accept'})
})

const {connect,windowRevision} = require('../fork-client')
const {PassThrough} = require('node:stream')
const {EventEmitter} = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const os = require('node:os')

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(),'liflex-bridge-'))
  t.after(()=>fs.rmSync(root,{recursive:true,force:true}))
  fs.writeFileSync(path.join(root,'install.json'),'{"python":"test"}')
  return root
}

test('bridge loss settles outstanding calls once and never resends a decision',async t=>{
  const children=[]
  let time=0
  const request = connect(fixture(t),()=>{
    const child=Object.assign(new EventEmitter(),{stdin:new PassThrough(), stdout:new PassThrough()})
    children.push(child)
    return child
  },()=>time)
  const submitted = request('decide',{action:'accept'},'r1')
  const snapshot = request('snapshot')
  children[0].emit('close')
  assert.equal((await submitted).status,'offline')
  assert.equal((await snapshot).status,'offline')
  assert.equal((await request('badge')).status,'offline')
  time+=1001
  const next=request('can_send',{sid:'one'})
  children[0].emit('error',new Error('late'))
  assert.equal(children.length,2)
  assert.equal(JSON.parse(children[1].stdin.read().toString()).op,'can_send')
  children[1].stdout.write('{"status":"ok"}\n')
  assert.equal((await next).status,'ok')
})

test('window revision tracks TSX and Electron code, ignoring renderer output',async t=>{
  const dir=fixture(t)
  fs.mkdirSync(path.join(dir,'renderer','src'),{recursive:true})
  const before=await windowRevision(dir)
  fs.mkdirSync(path.join(dir,'renderer','dist'))
  fs.writeFileSync(path.join(dir,'renderer','dist','index.html'),'generated')
  assert.equal(before,await windowRevision(dir))
  fs.writeFileSync(path.join(dir,'renderer','src','view.tsx'),'changed')
  const changed=await windowRevision(dir)
  assert.notEqual(changed,before)
  fs.writeFileSync(path.join(dir,'main.js'),'changed')
  assert.notEqual(changed,await windowRevision(dir))
})

test('closed panel badge gates writes through delayed verification and pins generations',async ()=>{
  let generation=1, release
  const calls=[]
  const request=async (op,payload)=>{
    calls.push([op,payload.window_generation])
    return {status:'ok',generation}
  }
  const panel=require('../fork-client').guardWindow(request,'same',async ()=>
    generation===1?'same':new Promise(resolve=>{release=resolve}))
  await panel('badge')
  await panel('select')
  assert.deepEqual(calls.at(-1),['select',1])
  generation++
  const pending=panel('badge')
  await Promise.resolve()
  assert.notEqual((await panel('decide')).status,'ok')
  release('changed')
  assert.equal((await pending).sourceChanged,true)
  assert.equal((await panel('decide')).status,'reopen')
  assert.equal(calls.filter(([op])=>op==='decide').length,0)
})
test('Vitest results under the Vite root do not invalidate an open window',async t=>{
  const root=fixture(t)
  const src=path.join(root,'renderer','src')
  fs.mkdirSync(src,{recursive:true})
  const before=await windowRevision(root)
  const cache=path.join(src,'node_modules','.vite','vitest','run')
  fs.mkdirSync(cache,{recursive:true})
  fs.writeFileSync(path.join(cache,'results.json'),'{"duration":10}')
  assert.equal(await windowRevision(root),before)
  fs.writeFileSync(path.join(cache,'results.json'),'{"duration":15}')
  assert.equal(await windowRevision(root),before)
  fs.writeFileSync(path.join(src,'index.html'),'changed')
  assert.notEqual(await windowRevision(root),before)
})
const {createWindowUpdate}=require('../fork-window-update')
function updateFixture(overrides={}) {
  const calls=[]
  const state={status:'ok',active:{phase:'running',generation:3,bundle:'A'},jobs:[],draining:false}
  const version={changed:true,id:'new',restart:false}
  const deps={
    snapshot:async()=>state,version:async()=>({...version}),build:async()=>new Map(),
    reserve:async()=>({status:'ok',ticket:'test'}),release:async()=>{},
    install:(...args)=>calls.push(args),...overrides
  }
  const updater=createWindowUpdate(deps)
  const apply=(expires=Date.now()+8000)=>updater.apply({id:'new',generation:3,state:{format:1},expires})
  return {state,version,calls,...updater,apply}
}

test('updates wait for all tasks and ignore stale or repeated window decisions',async()=>{
  const t=updateFixture()
  t.state.jobs=['chat','terminal']
  assert.equal((await t.prepare(3)).status,'busy')
  t.state.jobs=[]
  assert.equal((await t.prepare(3)).status,'ready')
  t.state.draining=true
  assert.equal((await t.apply()).status,'busy')
  t.state.draining=false
  await t.prepare(3)
  t.state.active.generation++
  assert.equal((await t.apply()).status,'busy')
  assert.equal(t.calls.length,0)
  t.state.active.generation=3
  await t.prepare(3)
  assert.equal((await t.apply()).status,'ok')
  assert.equal((await t.apply()).status,'stale')
  assert.equal(t.calls.length,1)
})

test('source drift and a failed renderer build preserve the existing window',async()=>{
  const t=updateFixture()
  await t.prepare(3)
  t.version.id='changed-again'
  assert.equal((await t.apply()).status,'busy')
  assert.equal(t.calls.length,0)
  const failure=updateFixture({build:async()=>{throw Error('syntax error')}})
  assert.equal((await failure.prepare(3)).status,'failed')
  assert.equal((await failure.apply()).status,'stale')
  assert.equal(failure.calls.length,0)
})

test('only one build can win and host code requires an Electron restart',async()=>{
  const t=updateFixture()
  t.version.restart=true
  const p=t.prepare(3)
  assert.equal((await t.prepare(3)).status,'busy')
  await p
  await Promise.all([t.apply(),t.apply()])
  assert.equal(t.calls.length,1)
  assert.equal(t.calls[0][0].restart,true)
})

test('imported styles invalidate the renderer without invalidating the host',async t=>{
  const dir=fixture(t)
  const css=path.join(dir,'renderer','css')
  fs.mkdirSync(css,{recursive:true})
  const host=await windowRevision(dir,true), before=await windowRevision(dir)
  fs.writeFileSync(path.join(css,'base.css'),'body{color:red}')
  assert.notEqual(await windowRevision(dir),before)
  assert.equal(await windowRevision(dir,true),host)
  fs.writeFileSync(path.join(dir,'preload.js'),'changed')
  assert.notEqual(await windowRevision(dir,true),host)
})
test('a late task prevents installation and a failed swap releases admission',async()=>{
  const task=updateFixture({reserve:async()=>({status:'busy'})})
  await task.prepare(3)
  assert.equal((await task.apply()).status,'busy')
  assert.equal(task.calls.length,0)
  const tickets=[]
  const failure=updateFixture({install:()=>{throw Error('failed')},release:async(_,t)=>tickets.push(t)})
  await failure.prepare(3)
  assert.equal((await failure.apply()).status,'failed')
  assert.deepEqual(tickets,['test'])
})
test('a late successful reservation cannot install after expiry',async()=>{
  let finish
  const freed=[]
  const t=updateFixture({reserve:()=>new Promise(resolve=>{finish=resolve}),release:async(_,id)=>freed.push(id)})
  await t.prepare(3)
  const result=await t.apply(Date.now()+50)
  assert.equal(result.status,'failed')
  finish({status:'ok',ticket:'late'})
  await new Promise(resolve=>setImmediate(resolve))
  assert.deepEqual(freed,['late'])
  assert.equal(t.calls.length,0)
})

test('drift under the reservation releases it without replacing the page',async()=>{
  const freed=[]
  const t=updateFixture({reserve:async()=>{
    t.version.id='changed'
    return {status:'ok',ticket:'drift'}
  },release:async(_,id)=>freed.push(id)})
  await t.prepare(3)
  assert.equal((await t.apply()).status,'busy')
  assert.deepEqual(freed,['drift'])
  assert.equal(t.calls.length,0)
})

test('note mutations require a matching window and preserve the original request',async()=>{
  const calls=[]
  const guarded=require('../fork-client').guardWindow(async(op,payload,rid)=>{
    calls.push({op,payload,rid})
    return {status:'ok',generation:7}
  },'v1',async()=>'v1')
  const data={sid:'one',action:'append',id:5,version:2,text:'Synthetic'}
  assert.equal((await guarded('notes',data,'r')).status,'reconnecting')
  await guarded('badge',{},'b')
  await guarded('notes',data,'r')
  assert.deepEqual(calls[1],{op:'notes',payload:{...data,desktop:true,window_generation:7},rid:'r'})
})
