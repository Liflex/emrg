const test = require('node:test')
const assert = require('node:assert/strict')
const fs=require('node:fs')
const {usesRussian} = require('../fork-client')

test('desktop messages and annotations follow the locale unless explicitly overridden', () => {
  for (const locale of ['ru', 'ru-RU', 'RU_ru']) assert.equal(usesRussian('',locale),true)
  for (const locale of ['en-US','zh-CN','rue']) assert.equal(usesRussian('',locale),false)
  assert.equal(usesRussian('ru','en-US'),true)
  assert.equal(usesRussian('en','ru-RU'),false)
  assert.equal(usesRussian('zh','ru-RU'),false)
})

test('the prepared window neither builds nor downloads', () => {
  const script=fs.readFileSync(require.resolve('../fork-main'),'utf8')
  assert.doesNotMatch(script,/npm|autoUpdater|loadURL|fetch\(/)
  assert.match(script,/require\('\.\/main\.js'\)/)
  const main=fs.readFileSync(require.resolve('../main'),'utf8')
  assert.match(main,/requestSingleInstanceLock/)
  assert.match(main,/loadURL\(personal.page\)/)
  assert.match(fs.readFileSync(require.resolve('../renderer/source.mjs'),'utf8'),/write:false/)
})
test('launcher strips incompatible Node runtime options',()=>{
  const text=fs.readFileSync(require('node:path').resolve(__dirname,'../../../bootstrap/launch.py'),'utf8')
  assert.match(text,/NODE_OPTIONS/)
  assert.match(text,/ELECTRON_RUN_AS_NODE/)
})

test('only the original desktop registers the remote resource protocol and retrieves remote images',()=>{
  const main=fs.readFileSync(require.resolve('../main'),'utf8')
  assert.match(main,/if \(!personal\) protocol\.registerSchemesAsPrivileged/)
  assert.match(main,/if \(!personal\) session\.fromPartition\(BROWSER_PARTITION\)\.protocol\.handle\(REMOTE_SCHEME/)
  assert.match(main,/personal \|\| !isRemoteSessionId\(sessionId\)\) return \{\}/)
  assert.match(main,/personal \? \(frame.messages \|\| \[\]\) : await remoteImages\.localize/)
  assert.match(main,/if \(personal && remoteSid !== null\) return/)
})

test('verified core updates notify once, never on cold start, failed startup or rollback',async t=>{
  const {sourceWindow}=require('../fork-source-window')
  const path=require('node:path')
  const dir=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'emrg-notice-'))
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}))
  const git=(...args)=>require('node:child_process').execFileSync('git',args,{cwd:dir,windowsHide:true,encoding:'utf8'}).trim()
  git('init','-q')
  function commit(){
    git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','--allow-empty','-qm','fixture')
    return git('rev-parse','HEAD')
  }
  const first=commit(), second=commit()
  const notices=[]
  let active={generation:1,bundle:first,previous:null,phase:'running'}
  const panel=await sourceWindow({
    dir,repo:dir,getWindow:()=>({isDestroyed:()=>false}),build:async()=>({}),serve:()=>{},
    request:async()=>({status:'ok',active}),
    notifyUpdate:(_,value)=>notices.push(value.generation)
  })
  await panel('snapshot')
  active={generation:2,bundle:second,previous:first,phase:'running'}
  await panel('snapshot')
  await panel('snapshot')
  for(let i=0;i<100&&!notices.length;i++) await new Promise(resolve=>setTimeout(resolve,30))
  assert.deepEqual(notices,[2])
  active={...active,generation:3,phase:'restoring'}
  await panel('snapshot')
  git('switch','--detach','-q',first)
  active={generation:4,bundle:first,previous:second,phase:'running'}
  await panel('snapshot')
  await new Promise(resolve=>setTimeout(resolve,250))
  assert.deepEqual(notices,[2])
})

test('personal mode refuses the original installer before checking, building or applying',()=>{
  const main=fs.readFileSync(require.resolve('../main'),'utf8')
  for(const name of ['checkUpdate','installUpdate','applyUpdate']){
    const handler=main.split('ipcMain.handle("emrg:'+name+'"')[1]
    assert.ok(handler,name)
    assert.match(handler,/^[^\n]+=> \{\s*if \(personal\) return \{ok:false,/)
  }
})
