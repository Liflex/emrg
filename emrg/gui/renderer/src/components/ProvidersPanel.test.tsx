import {StrictMode} from 'react'
import {act, fireEvent, render, screen, within} from '@testing-library/react'
import {afterEach, beforeEach, it, expect, vi} from 'vitest'
import {ForkContext} from '../lib/forkContext'
import type {Data, Provider, Reply, Snapshot} from '../lib/forkProtocol'
import {PickModel,ProvidersPanel} from './ProvidersPanel'

const http:Provider={id:'local',url:'http://localhost/v1',models:['chat'],has_key:true,
  context_window:131072,vision:false,delegation:true}
const codex:Provider={id:'managed',kind:'codex',url:'',models:['one','two'],effort:'low',
  has_key:false,context_window:131072,vision:false,delegation:false}
const catalog=[{model:'one',efforts:['low','high']},{model:'two',efforts:['low']}]
const checking:Reply={status:'checking',ticket:'test-ticket'}
const checked:Reply={...checking,status:'ok',catalog}

function renderPanel(providers:Provider[]=[],choices:Snapshot['choices']=[]){
  const call=vi.fn<(op:string,payload?:Data)=>Promise<Reply>>().mockResolvedValue({status:'ok'})
  const data:Snapshot={status:'ok',providers,choices,modules:[],cards:[],messages:[],
    active:{bundle:'test',generation:1,previous:null},jobs:[],draining:false,errors:[]}
  const panel=(snapshot:Snapshot)=><StrictMode><ForkContext.Provider value={{data:snapshot,call}}>
    <PickModel scope="chat/test" label="Текущий чат"/>
    <ProvidersPanel/>
  </ForkContext.Provider></StrictMode>
  const view=render(panel(data))
  return {...view,call,refresh:()=>view.rerender(panel({...data}))}
}

const button=(name:string)=>screen.getByRole('button',{name})
const type=()=>screen.getByLabelText('Тип провайдера')
const save=()=>button('Сохранить')
const effort=()=>screen.getByLabelText('Уровень рассуждений')
const name=(value:string)=>fireEvent.change(screen.getByLabelText('Имя'),{target:{value}})
const changeType=(value:string)=>act(async()=>{fireEvent.change(type(),{target:{value}})})
const tick=(ms:number)=>act(async()=>{await vi.advanceTimersByTimeAsync(ms)})
const click=(label:string)=>act(async()=>{fireEvent.click(button(label))})

beforeEach(()=>vi.useFakeTimers())
afterEach(()=>vi.useRealTimers())

it('preserves the default HTTP form and its save payload',async()=>{
  const {call}=renderPanel([http])
  expect(type()).toHaveValue('http')
  expect(screen.getByLabelText('Ключ API')).toHaveAttribute('type','password')
  expect(screen.getByLabelText('Самоулучшение')).toHaveValue('')
  expect(call).not.toHaveBeenCalled()
  await click('local')
  expect(type()).toBeDisabled()
  expect(screen.getByLabelText('Ключ API')).toHaveValue('')
  await click('Сохранить')
  expect(call).toHaveBeenCalledExactlyOnceWith('provider',{provider:{id:'local',url:http.url,
    models:['chat'],delegation:true,delegation_url:http.url,context_window:131072,vision:false},secret:null})
})

it('checks Codex once when explicitly selected and saves only on submit',async()=>{
  const {call,refresh}=renderPanel()
  call.mockResolvedValueOnce(checking).mockResolvedValueOnce(checking).mockResolvedValueOnce(checked)
  expect(call).not.toHaveBeenCalled()
  expect(screen.getByText('Самоулучшение выключено, пока вы отдельно не выберете фоновую модель.')).toBeInTheDocument()
  await click('Подключить Codex')
  expect(screen.queryByLabelText('Адрес API')).toBeNull()
  expect(screen.queryByLabelText('Ключ API')).toBeNull()
  expect(screen.getByText('codex login')).toBeInTheDocument()
  expect(screen.getByLabelText('Разрешить подзадачи из других провайдеров')).not.toBeChecked()
  expect(save()).toBeDisabled()
  expect(call).toHaveBeenNthCalledWith(1,'codex_check',{})
  expect(screen.getByText('Проверяем вход и доступные модели…')).toBeInTheDocument()
  expect(save().closest('form')).toHaveAttribute('data-editing','true')
  await tick(599)
  expect(call).toHaveBeenCalledTimes(1)
  await tick(601)
  expect(call).toHaveBeenNthCalledWith(2,'codex_check',{ticket:'test-ticket'})
  expect(call).toHaveBeenNthCalledWith(3,'codex_check',{ticket:'test-ticket'})
  refresh()
  await tick(2000)
  expect(call).toHaveBeenCalledTimes(3)
  expect(save()).toBeDisabled()

  name('manual-codex')
  fireEvent.click(screen.getByRole('checkbox',{name:'one'}))
  fireEvent.change(effort(),{target:{value:'high'}})
  fireEvent.click(screen.getByRole('checkbox',{name:'two'}))
  expect(within(effort()).getByRole('option',{name:'Высокий (недоступен)'})).toBeDisabled()
  expect(save()).toBeDisabled()
  expect(within(effort()).getByRole('option',{name:'По умолчанию'})).toBeEnabled()
  fireEvent.change(effort(),{target:{value:'low'}})
  await click('Сохранить')
  expect(call).toHaveBeenNthCalledWith(4,'provider',{provider:{kind:'codex',id:'manual-codex',
    models:['one','two'],effort:'low',delegation:false,ticket:'test-ticket'}})
  expect(call).toHaveBeenCalledTimes(4)
  expect(screen.getByText('Профиль сохранён')).toBeInTheDocument()
  expect(screen.getByText(/Выберите сохранённую модель/)).toBeInTheDocument()
  expect(screen.getByLabelText('Самоулучшение')).toHaveValue('')
  expect(save()).toBeDisabled()
  expect(save().closest('form')).not.toHaveAttribute('data-editing')
})

it('shows verified saved efforts before a manual refresh and still requires a ticket to save edits',async()=>{
  const {call}=renderPanel([{...codex,efforts:{one:['low','high'],two:['low']}}])
  call.mockResolvedValueOnce(checked)
  await click('managed')
  expect(effort()).toBeEnabled()
  expect(within(effort()).getByRole('option',{name:'Низкий'})).toBeEnabled()
  expect(within(effort()).queryByRole('option',{name:'Высокий'})).toBeNull()
  fireEvent.change(effort(),{target:{value:'default'}})
  expect(save()).toBeDisabled()
  await click('Сбросить ввод')
  expect(effort()).toHaveValue('low')
  expect(call).not.toHaveBeenCalled()
  await click('Проверить Codex')
  expect(call).toHaveBeenCalledExactlyOnceWith('codex_check',{})
  expect(save()).toBeEnabled()
})

it('sets or inherits Codex reasoning for the exact selected scope and model',()=>{
  const {call}=renderPanel([http,{...codex,efforts:{one:['default','low','high','high'],two:['low']}}],[
    {scope:'chat/test',provider:codex.id,model:'one',effort:'high'},
    {scope:'default',provider:codex.id,model:'two',effort:'default'},
    {scope:'background',provider:http.id,model:'chat'},
  ])
  const chat=screen.getByLabelText('Текущий чат — уровень рассуждений')
  const defaults=screen.getByLabelText('Новые чаты — уровень рассуждений')
  expect(chat).toHaveValue('high')
  expect(defaults).toHaveValue('default')
  expect(within(chat).getAllByRole('option',{name:'Высокий'})).toHaveLength(1)
  expect(within(defaults).queryByRole('option',{name:'Высокий'})).toBeNull()
  expect(screen.queryByLabelText('Самоулучшение — уровень рассуждений')).toBeNull()
  fireEvent.change(chat,{target:{value:''}})
  fireEvent.change(chat,{target:{value:'default'}})
  fireEvent.change(defaults,{target:{value:'low'}})
  expect(call.mock.calls).toEqual([
    ['select',{scope:'chat/test',provider:codex.id,model:'one',effort:''}],
    ['select',{scope:'chat/test',provider:codex.id,model:'one',effort:'default'}],
    ['select',{scope:'default',provider:codex.id,model:'two',effort:'low'}],
  ])
})

it('opens the saved default provider with the inherited chat model and reasoning',()=>{
  const {call}=renderPanel([{...codex,efforts:{one:['low','high'],two:['low']}}],
    [{scope:'default',provider:codex.id,model:'one',effort:'high'}])
  expect(type()).toHaveValue('codex')
  expect(screen.getByLabelText('Текущий чат')).toHaveDisplayValue('По умолчанию · managed / one')
  const level=screen.getByLabelText('Текущий чат — уровень рассуждений')
  expect(level).toHaveValue('high')
  fireEvent.change(level,{target:{value:'low'}})
  expect(call).toHaveBeenCalledWith('select',{scope:'chat/test',provider:codex.id,model:'one',effort:'low'})
})

it('allows background reasoning only after choosing a model and clears the background route explicitly',()=>{
  const {call}=renderPanel([{...codex,efforts:{one:['low','high']}}],[{scope:'background',provider:codex.id,model:'one'}])
  const model=screen.getByLabelText('Самоулучшение')
  const reasoning=screen.getByLabelText('Самоулучшение — уровень рассуждений')
  expect(model).toHaveAccessibleDescription('Фоновая модель выбирается отдельно от модели для чатов.')
  expect(reasoning).toHaveValue('')
  fireEvent.change(reasoning,{target:{value:'high'}})
  fireEvent.change(model,{target:{value:''}})
  expect(call.mock.calls).toEqual([
    ['select',{scope:'background',provider:codex.id,model:'one',effort:'high'}],
    ['select',{scope:'background',clear:true}],
  ])
})

it('revokes delegation offline without submitting credentials or the old catalog',async()=>{
  const {call}=renderPanel([{...codex,delegation:true}])
  await click('managed')
  fireEvent.click(screen.getByLabelText('Разрешить подзадачи из других провайдеров'))
  expect(save()).toBeEnabled()
  await click('Сохранить')
  expect(call).toHaveBeenCalledTimes(1)
  expect(call).toHaveBeenCalledWith('provider',{provider:{id:'managed',kind:'codex',revoke_delegation:true}})
})

it('resets the model, effort and delegation draft and discards a late check reply',async()=>{
  const {call}=renderPanel([codex])
  let resolve!: (reply:Reply)=>void
  call.mockResolvedValueOnce(checking).mockImplementationOnce(()=>new Promise(done=>{resolve=done}))
  await click('managed')
  expect(type()).toHaveValue('codex')
  expect(type()).toBeDisabled()
  expect(screen.getByLabelText('Имя')).toHaveAttribute('readonly')
  expect(effort()).toHaveValue('low')
  expect(save()).toBeDisabled()
  expect(call).not.toHaveBeenCalled()
  const delegation=screen.getByLabelText('Разрешить подзадачи из других провайдеров')
  fireEvent.click(delegation)
  expect(save().closest('form')).toHaveAttribute('data-editing','true')
  await click('Проверить Codex')
  await tick(600)
  await click('Сбросить ввод')
  await act(async()=>resolve(checked))
  expect(delegation).not.toBeChecked()
  expect(screen.getByRole('checkbox',{name:'two'})).toBeDisabled()
  expect(save().closest('form')).not.toHaveAttribute('data-editing')
  expect(save()).toBeDisabled()
  await tick(1000)
  expect(call).toHaveBeenCalledTimes(2)
})

it('stops polling when switching profiles',async()=>{
  const {call}=renderPanel([http,codex])
  call.mockResolvedValueOnce(checking)
  await click('managed')
  await click('Проверить Codex')
  await click('local')
  await tick(40_000)
  expect(call).toHaveBeenCalledExactlyOnceWith('codex_check',{})
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByLabelText('Адрес API')).toHaveValue(http.url)
})

it('keeps the new check active when an earlier cancelled check resolves',async()=>{
  const {call}=renderPanel()
  let resolve!: (reply:Reply)=>void
  call.mockImplementationOnce(()=>new Promise(done=>{resolve=done}))
    .mockResolvedValueOnce({...checking,ticket:'next-ticket'})
    .mockResolvedValueOnce({...checked,ticket:'next-ticket'})
  await changeType('codex')
  await click('Остановить ожидание')
  await click('Проверить Codex')
  await act(async()=>resolve({status:'codex_login'}))
  expect(screen.queryByRole('alert')).toBeNull()
  await tick(600)
  expect(call).toHaveBeenNthCalledWith(3,'codex_check',{ticket:'next-ticket'})
  expect(screen.getByRole('checkbox',{name:'one'})).toBeEnabled()
  await tick(40_000)
  expect(call).toHaveBeenCalledTimes(3)
})

it('times out a pending poll at 40 seconds and ignores its eventual result',async()=>{
  const {call}=renderPanel()
  let resolve!: (reply:Reply)=>void
  call.mockResolvedValueOnce(checking).mockImplementationOnce(()=>new Promise(done=>{resolve=done}))
  await changeType('codex')
  await tick(40_000)
  expect(screen.getByRole('alert')).toHaveTextContent('40 секунд')
  await act(async()=>resolve(checked))
  expect(screen.queryByRole('checkbox',{name:'one'})).toBeNull()
  expect(button('Проверить Codex')).toBeEnabled()
  expect(save()).toBeDisabled()
  expect(call).toHaveBeenCalledTimes(2)
})

it.each([
  ['codex_missing','не найден'], ['codex_login','codex login'], ['codex_unsupported','не поддерживается'],
  ['codex_failed','не удалась'], ['busy','занят'], ['stale','устарел'],
])('shows recovery guidance for %s',async(status,message)=>{
  const {call}=renderPanel()
  call.mockResolvedValueOnce(checking).mockResolvedValueOnce({status})
  await changeType('codex')
  await tick(40_000)
  expect(screen.getByRole('alert')).toHaveTextContent(message)
  expect(button('Проверить Codex')).toBeEnabled()
  expect(save()).toBeDisabled()
  expect(call).toHaveBeenCalledTimes(2)
})

it.each([
  ['codex_account','Создайте профиль с новым именем'], ['codex_in_use','Удаляемая модель ещё используется'],
])('keeps the existing profile and requires a fresh check after %s',async(status,message)=>{
  const {call}=renderPanel([codex])
  call.mockResolvedValueOnce(checking).mockResolvedValueOnce({...checked,catalog:catalog.slice(0,1)})
    .mockResolvedValueOnce({status})
  await click('managed')
  await click('Проверить Codex')
  await tick(600)
  const unavailable=screen.getByRole('checkbox',{name:'two (недоступна)'})
  expect(unavailable).toBeChecked()
  expect(save()).toBeDisabled()
  fireEvent.click(unavailable)
  await click('Сохранить')
  expect(call).toHaveBeenNthCalledWith(3,'provider',{provider:{kind:'codex',id:codex.id,
    models:['one'],effort:'low',delegation:false,ticket:'test-ticket'}})
  expect(screen.getByRole('alert')).toHaveTextContent(message)
  expect(save()).toBeDisabled()
  expect(save().closest('form')).toHaveAttribute('data-editing','true')
  expect(call).toHaveBeenCalledTimes(3)
})

it('blocks changing an existing HTTP ID to Codex through the new provider form',async()=>{
  const {call}=renderPanel([http])
  call.mockResolvedValueOnce(checking).mockResolvedValueOnce(checked)
  await changeType('codex')
  name(http.id)
  await tick(600)
  fireEvent.click(screen.getByRole('checkbox',{name:'one'}))
  await click('Сохранить')
  expect(screen.getByRole('alert')).toHaveTextContent('Это имя уже занято')
  expect(call).toHaveBeenCalledTimes(2)
})
