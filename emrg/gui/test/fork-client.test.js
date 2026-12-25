const test = require('node:test')
const assert = require('node:assert/strict')
const {envelope} = require('../fork-client')
test('request id and operation cannot be overridden by data', () => {
  assert.deepEqual(envelope('send', {op:'decide',rid:'bad',body:'accept'}, 'a'),
    {op:'send',rid:'a',body:'accept'})
})
