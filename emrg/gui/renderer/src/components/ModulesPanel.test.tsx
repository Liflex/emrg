import {ForkContext} from '../lib/forkContext'
import type {Snapshot} from '../lib/forkProtocol'
import {render,screen,fireEvent} from '@testing-library/react'
import {it,expect} from 'vitest'
import {ModulesPanel} from './ModulesPanel'
it('allows a core with no modules',()=>{
 render(<ModulesPanel/>)
 expect(screen.getByText('Нет установленных модулей')).toBeInTheDocument()
})

it('explains dependencies and allows revocation while suspended',()=>{
  const data={active:{generation:7},modules:[
    {id:'draft',permissions:[],view:{title:'Draft',fields:['generation']},error:'uncommitted_module'},
    {id:'parent',permissions:[],enabled:true,granted:true,dependants:['child']},
    {id:'paused',permissions:[],enabled:false,granted:true,error:'missing_module'}
  ]} as unknown as Snapshot
  const calls:string[]=[]
  render(<ForkContext.Provider value={{data,call:async (op,payload)=>{
    calls.push(op+' '+payload?.id+' '+payload?.enabled)
    return {status:'changed'}
  }}}><ModulesPanel/></ForkContext.Provider>)
  expect(screen.getByText('Разрешить и включить')).toBeDisabled()
  fireEvent.click(screen.getByText('Предпросмотр без включения'))
  expect(screen.getByText('generation · 7')).toBeInTheDocument()
  expect(screen.getByText('Сначала отключите child')).toBeInTheDocument()
  expect(screen.getByText('Отключить')).toBeDisabled()
  fireEvent.click(screen.getByText('Отозвать разрешение'))
  expect(calls).toEqual(['module paused false'])
})
