const test = require('node:test')
const assert = require('node:assert/strict')
const fs=require('node:fs')
test('the prepared window neither builds nor downloads', () => {
  const script=fs.readFileSync(require.resolve('../fork-main'),'utf8')
  assert.doesNotMatch(script,/npm|autoUpdater|loadURL|fetch\(/)
  assert.match(script,/requestSingleInstanceLock/)
  assert.match(script,/loadFile/)
})
test('launcher strips incompatible Node runtime options',()=>{
  const text=fs.readFileSync(require('node:path').resolve(__dirname,'../../../bootstrap/launch.py'),'utf8')
  assert.match(text,/NODE_OPTIONS/)
  assert.match(text,/ELECTRON_RUN_AS_NODE/)
})
