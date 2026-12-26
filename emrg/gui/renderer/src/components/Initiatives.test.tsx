import {cleanup, render, screen, fireEvent, waitFor} from '@testing-library/react'
import {afterEach, beforeEach, it, expect, vi} from 'vitest'
import {Initiatives} from './Initiatives'

const note = {id:17,version:1,text:'Сбой окна',source:'owner',state:'open',sid:'s1',message:'m1',history:[]}
beforeEach(()=>localStorage.setItem('emrg.locale','ru'))
afterEach(()=>{cleanup();localStorage.clear()})

it('shows the same id after reopening without replaying writes', async()=>{
  const send=vi.fn().mockResolvedValue({status:'ok',notes:[note]})
  const open=vi.fn()
  const view=render(<Initiatives sid="s1" send={send} onChat={open}/>)
  fireEvent.click(await screen.findByText(/№17/))
  fireEvent.click(screen.getByText('Перейти к чату'))
  expect(open).toHaveBeenCalledWith('s1','m1')
  view.unmount()
  render(<Initiatives sid="s1" send={send} onChat={open}/>)
  expect(await screen.findByText(/№17/)).toBeTruthy()
  expect(send.mock.calls.map(c=>c[1].action)).toEqual(['list','list'])
})

it('adds without a provider and asks before deleting the displayed revision',async()=>{
  let saved=false
  const send=vi.fn(async(_op,payload)=>{
    if(payload.action==='add')saved=true
    if(payload.action==='delete')return {status:'stale'}
    return {status:'ok',notes:saved?[note]:[],note}
  })
  render(<Initiatives sid={null} send={send} onChat={vi.fn()}/>)
  await screen.findByText('Поручений пока нет')
  fireEvent.change(screen.getByLabelText('Что разобрать позже?'),{target:{value:note.text}})
  fireEvent.click(screen.getByText('Записать'))
  await screen.findByText('Записано под №17')
  fireEvent.click(await screen.findByText('Удалить'))
  expect(send.mock.calls.filter(c=>c[1].action==='delete')).toHaveLength(0)
  fireEvent.click(screen.getByText('Подтвердить удаление'))
  await waitFor(()=>expect(send.mock.calls.find(c=>c[1].action==='delete')?.[1]).toMatchObject({id:17,version:1}))
  expect(await screen.findByRole('alert')).toBeTruthy()
})

it('keeps the original revision on manual retry after a lost reply', async()=>{
  let version=1
  const send=vi.fn(async(_op,payload,_rid)=>{
    if(payload.action==='append'){
      version=2
      return {status:'offline'}
    }
    return {status:'ok',notes:[{...note,version}]}
  })
  render(<Initiatives sid="s1" send={send} onChat={vi.fn()}/>)
  fireEvent.click(await screen.findByText(/№17/))
  fireEvent.change(screen.getByLabelText('Дополнить'),{target:{value:'Повтор'}})
  fireEvent.change(screen.getByLabelText('Что разобрать позже?'),{target:{value:'Другая запись'}})
  expect(screen.getByText('Записать')).toBeDisabled()
  fireEvent.click(screen.getByText('Дополнить'))
  await screen.findByRole('alert')
  await waitFor(()=>expect(screen.getByText('Дополнить')).toBeEnabled())
  expect(send.mock.calls.filter(c=>c[1].action==='append')).toHaveLength(1)
  fireEvent.click(screen.getByText('Дополнить'))
  await screen.findByRole('alert')
  const writes=send.mock.calls.filter(c=>c[1].action==='append')
  expect(writes[1]).toEqual(writes[0])
  expect(writes[1][1].version).toBe(1)
})
