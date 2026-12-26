import {act, fireEvent, render, screen, within} from '@testing-library/react'
import {afterEach, beforeEach, it, expect, vi} from 'vitest'
import {ForkContext} from '../lib/forkContext'
import type {Data, Provider, Reply, Snapshot} from '../lib/forkProtocol'
import {ProvidersPanel} from './ProvidersPanel'

const http:Provider={id:'local',url:'http://localhost/v1',models:['chat'],has_key:true,
  context_window:131072,vision:false,delegation:true}
const codex:Provider={id:'managed',kind:'codex',url:'',models:['one','two'],effort:'low',
  has_key:false,context_window:131072,vision:false,delegation:false}
const catalog=[{model:'one',efforts:['low','high']},{model:'two',efforts:['low']}]
const checking:Reply={status:'checking',ticket:'test-ticket'}
const checked:Reply={...checking,status:'ok',catalog}

function renderPanel(providers:Provider[]=[]){
  const call=vi.fn<(op:string,payload?:Data)=>Promise<Reply>>().mockResolvedValue({status:'ok'})
  const data:Snapshot={status:'ok',providers,choices:[],modules:[],cards:[],messages:[],
    active:{bundle:'test',generation:1,previous:null},jobs:[],draining:false,errors:[]}
  const view=render(<ForkContext.Provider value={{data,call}}><ProvidersPanel/></ForkContext.Provider>)
  return {...view,call}
}

const button=(name:string)=>screen.getByRole('button',{name})
const type=()=>screen.getByLabelText('Тип провайдера')
const save=()=>button('Сохранить')
const effort=()=>screen.getByLabelText('Уровень рассуждений')
const name=(value:string)=>fireEvent.change(screen.getByLabelText('Имя'),{target:{value}})
const changeType=(value:string)=>fireEvent.change(type(),{target:{value}})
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

it('checks Codex on demand, offers common efforts, and saves without routing or HTTP fields',async()=>{
  const {call}=renderPanel()
  call.mockResolvedValueOnce(checking).mockResolvedValueOnce(checking).mockResolvedValueOnce(checked)
  changeType('codex')
  expect(call).not.toHaveBeenCalled()
  expect(screen.queryByLabelText('Адрес API')).toBeNull()
  expect(screen.queryByLabelText('Ключ API')).toBeNull()
  expect(screen.getByText('codex login')).toBeInTheDocument()
  expect(screen.getByLabelText('Разрешить подзадачи из других провайдеров')).not.toBeChecked()
  expect(save()).toBeDisabled()
  await click('Проверить Codex')
  expect(call).toHaveBeenNthCalledWith(1,'codex_check',{})
  expect(screen.getByText('Проверяем вход и доступные модели…')).toBeInTheDocument()
  expect(save().closest('form')).toHaveAttribute('data-editing','true')
  await tick(599)
  expect(call).toHaveBeenCalledTimes(1)
  await tick(601)
  expect(call).toHaveBeenNthCalledWith(2,'codex_check',{ticket:'test-ticket'})
  expect(call).toHaveBeenNthCalledWith(3,'codex_check',{ticket:'test-ticket'})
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
  expect(save()).toBeDisabled()
  expect(save().closest('form')).not.toHaveAttribute('data-editing')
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
  changeType('codex')
  await click('Проверить Codex')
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
  changeType('codex')
  await click('Проверить Codex')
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
  changeType('codex')
  await click('Проверить Codex')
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
  changeType('codex')
  name(http.id)
  await click('Проверить Codex')
  await tick(600)
  fireEvent.click(screen.getByRole('checkbox',{name:'one'}))
  await click('Сохранить')
  expect(screen.getByRole('alert')).toHaveTextContent('Это имя уже занято')
  expect(call).toHaveBeenCalledTimes(2)
})
