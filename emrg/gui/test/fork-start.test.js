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
