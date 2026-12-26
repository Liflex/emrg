import {act,fireEvent,render,screen} from '@testing-library/react'
import {expect,it,vi} from 'vitest'
import {ForkContext} from '../lib/forkContext'
import type {Reply,Snapshot} from '../lib/forkProtocol'
import {UpstreamWatch} from './UpstreamWatch'

const intervalLabel='Интервал проверки оригинала'
const aiLabel='Разбор обновлений агентом'
const background={scope:'background',provider:'test-provider',model:'test-model'}
const snapshot:Snapshot={
  status:'ok',providers:[],choices:[],modules:[],cards:[],messages:[],
  active:{generation:1,bundle:'test',previous:null},jobs:[],draining:false,errors:[]
}

function show(overrides:Partial<Snapshot>={}){
  const call=vi.fn().mockResolvedValue({status:'ok'})
  const view=(state:Partial<Snapshot>)=><ForkContext.Provider value={{data:{...snapshot,...state},call}}>
    <UpstreamWatch/>
  </ForkContext.Provider>
  const {rerender}=render(view(overrides))
  return {call,update:(state:Partial<Snapshot>)=>rerender(view(state))}
}

it('defaults to off and sends only the interval on explicit changes',async()=>{
  const {call,update}=show()
  const interval=screen.getByRole('combobox',{name:intervalLabel})
  expect(interval).toHaveValue('0')
  expect(screen.getAllByRole('option').map(option=>option.getAttribute('value'))).toEqual(['0','3','6','12','24'])
  expect(screen.queryByRole('checkbox',{name:aiLabel})).toBeNull()
  expect(call).not.toHaveBeenCalled()

  await act(async()=>fireEvent.change(interval,{target:{value:'6'}}))
  expect(call).toHaveBeenLastCalledWith('upstream_daily',{enabled:true,hours:6})

  update({upstream_daily:true,upstream_hours:6,upstream_ai:true,choices:[background]})
  expect(interval).toHaveValue('6')
  expect(screen.getByRole('checkbox',{name:aiLabel})).toBeChecked()
  expect(call).toHaveBeenCalledTimes(1)
  await act(async()=>fireEvent.change(interval,{target:{value:'0'}}))
  expect(call).toHaveBeenLastCalledWith('upstream_daily',{enabled:false,hours:24})
  update({upstream_daily:false,upstream_hours:6,upstream_ai:false})
  expect(screen.queryByRole('checkbox',{name:aiLabel})).toBeNull()
  expect(call).toHaveBeenCalledTimes(2)
})

it('requires a background choice to opt in and allows opting out after it is cleared',async()=>{
  const {call,update}=show({upstream_daily:true,choices:[{...background,scope:'default'}]})
  const interval=screen.getByRole('combobox',{name:intervalLabel})
  const ai=screen.getByRole('checkbox',{name:aiLabel})
  expect(interval).toHaveValue('24')
  expect(ai).toBeDisabled()

  update({upstream_daily:true,upstream_hours:4,choices:[background]})
  expect(interval).toHaveValue('24')
  expect(ai).toBeEnabled()
  expect(ai).toHaveAccessibleDescription(/test-model.*публичные изменения и результаты проверок.*изолированном запуске.*решение о применении остаётся за вами/i)
  expect(call).not.toHaveBeenCalled()

  await act(async()=>fireEvent.click(ai))
  expect(call).toHaveBeenLastCalledWith('upstream_daily',{enabled:true,ai:true})
  update({upstream_daily:true,upstream_ai:true})
  expect(ai).toBeChecked()
  expect(ai).toBeEnabled()
  await act(async()=>fireEvent.click(ai))
  expect(call).toHaveBeenLastCalledWith('upstream_daily',{enabled:true,ai:false})
  expect(call).toHaveBeenCalledTimes(2)
})

it('disables the controls while saving or draining',async()=>{
  const state={upstream_daily:true,upstream_hours:12,choices:[background]}
  const {call,update}=show(state)
  let finish!:(reply:Reply)=>void
  call.mockReturnValueOnce(new Promise<Reply>(resolve=>{finish=resolve}))
  const interval=screen.getByRole('combobox',{name:intervalLabel})
  const ai=screen.getByRole('checkbox',{name:aiLabel})
  const manual=screen.getByRole('button',{name:'Проверить оригинал'})
  fireEvent.change(interval,{target:{value:'3'}})
  expect(interval).toBeDisabled()
  expect(ai).toBeDisabled()
  expect(manual).toBeDisabled()
  await act(async()=>finish({status:'error'}))
  expect(interval).toHaveValue('12')
  expect(interval).toBeEnabled()
  expect(ai).toBeEnabled()
  expect(manual).toBeEnabled()
  update({...state,draining:true})
  expect(interval).toBeDisabled()
  expect(ai).toBeDisabled()
  expect(manual).toBeDisabled()
})

it('shows the local due time and review states while keeping the manual check separate',()=>{
  const due=1798298000
  const state={upstream_daily:true,upstream_due:due}
  const {call,update}=show({...state,upstream_status:'reviewing',jobs:['upstream']})
  const manual=screen.getByRole('button',{name:'Проверить оригинал'})
  const date=new Date(due*1000)
  const time=screen.getByText(date.toLocaleString('ru-RU',{dateStyle:'short',timeStyle:'short'}))
  expect(time).toHaveAttribute('datetime',date.toISOString())
  expect(screen.getByRole('status')).toHaveTextContent('Агент разбирает обновления…')
  expect(manual).toBeDisabled()
  update({...state,upstream_status:'review_failed'})
  expect(screen.getByRole('status')).toHaveTextContent('Агенту не удалось разобрать обновления.')
  update({...state,upstream_status:'needs_model'})
  expect(screen.getByRole('status')).toHaveTextContent('Для разбора обновлений нужна фоновая модель.')
  update({...state,upstream_due:null,upstream_status:'reviewed'})
  expect(screen.queryByText(/Следующая проверка/)).toBeNull()
  expect(screen.getByRole('status')).toHaveTextContent('Разбор обновлений готов')
  expect(manual).toBeEnabled()
  expect(call).not.toHaveBeenCalled()
  fireEvent.click(manual)
  expect(call).toHaveBeenCalledExactlyOnceWith('upstream')
})
