import {afterEach,expect,it,vi} from 'vitest'
import {fireEvent,render,screen,waitFor} from '@testing-library/react'
import {ModelChip} from './ModelChip'
import type {Choice} from '../lib/forkProtocol'

const codex={id:'codex',kind:'codex',models:['one','two'],effort:'low',efforts:{one:['low','high'],two:['low']}}
const http={id:'other',models:['local']}
const defaults={scope:'default',provider:'codex',model:'one'}
function setup(sid:string|null,choices:Choice[],providers=[codex,http]){
  const request=vi.fn(async(op:string,data:Choice&{clear?:boolean})=>{
    if(op==='select'){
      choices=choices.filter(c=>c.scope!==data.scope)
      if(!data.clear)choices.push(data)
      return {status:'ok'}
    }
    return {status:'ok',providers,choices}
  })
  vi.stubGlobal('liflex',{request})
  render(<ModelChip connected globalModel="" sid={sid} vision={false} onList={vi.fn()} onChoose={vi.fn()}/>)
  return request
}
afterEach(()=>vi.unstubAllGlobals())

it('opens an empty menu with an explicit setup action before the first session',async()=>{
  setup(null,[],[])
  const open=vi.fn()
  window.addEventListener('liflex-providers',open,{once:true})
  fireEvent.click(screen.getByTestId('conn-status'))
  const setupButton=await screen.findByText('Подключить провайдера')
  expect(open).not.toHaveBeenCalled()
  fireEvent.click(setupButton)
  expect(open).toHaveBeenCalledOnce()
})
it('can set a default before creating a session and offers only verified effort levels',async()=>{
  const request=setup(null,[])
  fireEvent.click(screen.getByTestId('conn-status'))
  fireEvent.click(await screen.findByText('codex / two'))
  await screen.findByRole('combobox')
  expect(request).toHaveBeenCalledWith('select',{...defaults,model:'two'},expect.any(String))
  expect(screen.queryByText('Высокий')).toBeNull()
})
it('pins effort to this chat and model, switches to HTTP and restores inheritance',async()=>{
  const request=setup('one',[defaults])
  const chip=screen.getByTestId('conn-status')
  fireEvent.change(await screen.findByRole('combobox'),{target:{value:'high'}})
  await waitFor(()=>expect(screen.getByRole('combobox')).toHaveValue('high'))
  expect(request).toHaveBeenCalledWith('select',{...defaults,scope:'chat/one',effort:'high'},expect.any(String))
  fireEvent.click(chip)
  fireEvent.click(await screen.findByText('other / local'))
  await waitFor(()=>expect(screen.queryByRole('combobox')).toBeNull())
  fireEvent.click(chip)
  fireEvent.click(await screen.findByText(/Как в новых чатах/))
  await waitFor(()=>expect(screen.getByRole('combobox')).toHaveValue(''))
  expect(request).toHaveBeenCalledWith('select',{scope:'chat/one',clear:true},expect.any(String))
})
