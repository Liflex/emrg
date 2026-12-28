import {afterEach,beforeEach,expect,it,vi} from 'vitest'
import {act,cleanup,fireEvent,render,screen,waitFor,within} from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {ForkPanel} from './ForkPanel'
import type {Card,Data,InitiativeStatus,Snapshot} from '../lib/forkProtocol'
import {refreshWindow,restoreWindow} from '../lib/windowHandoff'

const active={generation:7,bundle:'current-revision',previous:'prior-revision'}
const initiative:InitiativeStatus={
  mode:'auto',directions:['defect'],routes:['fixture / alpha'],available:['fixture / alpha'],
  background:'fixture / alpha',calls:2,tokens:1200,paused:false,reason:'',
  limits:{calls:20,tokens:100000},jobs:{},observations:[],
}
const installed:Card={id:'i',source:'initiative',rev:2,version:6,state:'applied',
  base:active.previous,summary:'Восстановление поручения',paths:['notes.py'],
  checks:{ok:true,independent:true},diff:'+ patch',previous_diff:'',dialog:'',
  comments:[],modules:[],risks:[],blockers:[],permissions:['notes.py'],applications:1,
  evidence:{archive_candidate:{id:active.bundle}},
}
const nativeShowModal=Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype,'showModal')

beforeEach(()=>localStorage.setItem('emrg.locale','ru'))
afterEach(()=>{
  cleanup()
  if(nativeShowModal)Object.defineProperty(HTMLDialogElement.prototype,'showModal',nativeShowModal)
  else Reflect.deleteProperty(HTMLDialogElement.prototype,'showModal')
  vi.unstubAllGlobals()
  localStorage.clear()
})

function openFork(current:()=>Snapshot, label='Изменения'){
  const request=vi.fn(async(op:string,_payload:Data)=>{
    if(op==='badge')return {status:'ok',generation:current().active.generation,count:0}
    if(op==='snapshot')return current()
    if(op==='notes')return {status:'ok',notes:[]}
    if(op==='initiative')return {status:'ok',initiative:current().initiative}
    if(op==='feature_log')return {status:'ok',catalog_version:1,catalog:[],local:[]}
    return {status:'ok'}
  })
  vi.stubGlobal('liflex',{request})
  const {container}=render(<ForkPanel sid={null} onChat={vi.fn()}/>)
  const dialog=container.querySelector('dialog')!
  // jsdom's dialog has no modal focus trap. Simulate only its open state.
  dialog.showModal=()=>{dialog.open=true}
  dialog.close=()=>{dialog.open=false;fireEvent(dialog,new Event('close'))}
  fireEvent.click(within(screen.getByRole('group',{name:'Разделы Liflex'})).getByRole('button',{name:label}))
  return request
}

function snapshot(overrides:Partial<Snapshot>={}):Snapshot{
  return {status:'ok',active,providers:[],choices:[],modules:[],cards:[],messages:[],
    jobs:[],draining:false,errors:[],initiative,...overrides}
}

it('confirms initiative rollback only for the same running generation and previous commit',async()=>{
  let state=snapshot({cards:[installed]})
  const request=openFork(()=>state)
  fireEvent.click(await screen.findByRole('button',{name:'Откатить эту инициативу'}))
  expect(screen.getByRole('button',{name:'Подтвердить откат на prior-rev'})).toHaveFocus()
  expect(request.mock.calls.filter(([op])=>op==='rollback')).toHaveLength(0)

  state=snapshot({cards:[installed],active:{generation:8,bundle:'new-revision',previous:active.bundle}})
  act(()=>window.dispatchEvent(new Event('liflex-changes')))
  await waitFor(()=>expect(screen.queryByRole('button',{name:/Подтвердить откат/})).not.toBeInTheDocument())
  expect(screen.queryByRole('button',{name:'Откатить эту инициативу'})).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:'Откатить версию'}))
  fireEvent.click(screen.getByRole('button',{name:'Подтвердить откат на current-r'}))
  await waitFor(()=>expect(request).toHaveBeenCalledWith('rollback',state.active,expect.any(String)))
})

it('uses the initiative bridge while a drain is in progress and does not replay Stop on reopen',async()=>{
  let state=snapshot({draining:true})
  const request=openFork(()=>state)
  const nav=screen.getByRole('navigation',{name:'Разделы Liflex'})
  fireEvent.click(within(nav).getByRole('button',{name:'На разбор'}))
  const stop=await screen.findByRole('button',{name:'Стоп'})
  expect(stop).toBeEnabled()
  expect(screen.getByRole('button',{name:'Выключить инициативы'})).toBeDisabled()
  state=snapshot({initiative:{...initiative,paused:true,reason:'stopped'}})
  fireEvent.click(stop)
  await screen.findByText('Остановлено владельцем')
  expect(request).toHaveBeenCalledWith('initiative',{action:'stop'},expect.any(String))
  act(()=>window.dispatchEvent(new Event('liflex-changes')))
  fireEvent.click(within(nav).getByRole('button',{name:'На разбор'}))
  expect(screen.getByRole('button',{name:'Стоп'})).toBeDisabled()
  expect(request.mock.calls.filter(([op,payload])=>op==='initiative'&&payload.action==='stop')).toHaveLength(1)
})

it('keeps eight keyboard-reachable sections and serves the legacy journal entry from the same tab',async()=>{
  vi.stubGlobal('innerWidth',320)
  let state=snapshot()
  const request=openFork(()=>state)
  const nav=screen.getByRole('navigation',{name:'Разделы Liflex'})
  const tabs=within(nav).getAllByRole('button')
  expect(tabs.map(tab=>tab.textContent)).toEqual([
    'Изменения','Провайдеры','Модули','На разбор','Личность','Знания','Статистика','Журнал',
  ])
  tabs[0].focus()
  const user=userEvent.setup()
  for(const tab of tabs.slice(1)){
    await user.tab()
    expect(tab).toHaveFocus()
  }
  expect(tabs[7]).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(tabs[7]).toHaveAttribute('aria-pressed','true')
  await screen.findByRole('heading',{name:'Журнал функций'})
  await user.click(tabs[5])
  expect(tabs[5]).toHaveAttribute('aria-pressed','true')
  const privatePane=await screen.findByRole('region',{name:'Знания'})
  expect(privatePane).toBeVisible()
  fireEvent.click(tabs[0])
  expect(privatePane).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:'Журнал функций'}))
  expect(tabs[7]).toHaveFocus()
  expect(request.mock.calls.filter(([op])=>op==='feature_log').map(([,payload])=>payload))
    .toEqual([{action:'list',generation:7}])
  state=snapshot({active:{...active,generation:8}})
  await act(async()=>{window.dispatchEvent(new Event('liflex-changes'))})
  expect(tabs[0]).toHaveFocus()
  fireEvent.click(tabs[7])
  await waitFor(()=>expect(request).toHaveBeenCalledWith('feature_log',{action:'list',generation:8},expect.any(String)))
})

it('opens the four direct rail sections and preserves an unsent review comment',async()=>{
  const review:Card={...installed,source:'order',state:'review',summary:'Fixture review'}
  const request=openFork(()=>snapshot({cards:[review]}),'Журнал')
  const rail=within(screen.getByRole('group',{name:'Разделы Liflex'}))
  const dialog=within(screen.getByRole('dialog',{name:'EMRG Liflex'}))
  const nav=within(dialog.getByRole('navigation',{name:'Разделы Liflex'}))
  const named=(name:string)=>({name,exact:true})
  const close=()=>fireEvent.click(dialog.getByRole('button',named('Закрыть')))
  await dialog.findByRole('heading',named('Журнал функций'))
  expect(nav.getByRole('button',named('Журнал'))).toHaveFocus()
  close()
  expect(rail.getByRole('button',named('Журнал'))).toHaveFocus()
  const user=userEvent.setup()
  await user.keyboard('{Enter}')
  expect(nav.getByRole('button',named('Журнал'))).toHaveFocus()
  fireEvent.click(nav.getByRole('button',named('Изменения')))
  const comment=await dialog.findByLabelText('Комментарий')
  fireEvent.change(comment,{target:{value:'Fixture unsent comment'}})
  for(const name of ['Статистика','На разбор','Личность','Журнал']){
    close()
    fireEvent.click(rail.getByRole('button',named(name)))
    expect(nav.getByRole('button',named(name))).toHaveAttribute('aria-pressed','true')
  }
  fireEvent.click(nav.getByRole('button',named('Изменения')))
  expect(comment).toHaveValue('Fixture unsent comment')
  expect(comment).toBeVisible()
  expect(request.mock.calls.some(([op])=>op==='decide')).toBe(false)
  expect(request.mock.calls.filter(([op])=>op==='feature_log')).toHaveLength(1)
})

it('restores legacy tab and proposal fields, never sending extra fields from a handoff',async()=>{
  const request=vi.fn(async(op:string,_payload:Data)=>{
    if(op==='window_state')return {status:'ok',state:{format:1,panel:{
      open:true,tab:3,expanded:true,paths:'fixture.py',feedback:'fixture task',kind:'feedback',daily:true,
      personaText:'private old field',recipientBinding:'private binding',
    }}}
    if(op==='snapshot')return snapshot()
    if(op==='notes')return {status:'ok',notes:[]}
    if(op==='window_prepare')return {status:'ready',id:'fixture-ticket'}
    return {status:'busy'}
  })
  vi.stubGlobal('liflex',{request})
  const display=vi.fn(function(this:HTMLDialogElement){
    this.open=true
  })
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{value:display,configurable:true})
  await restoreWindow()
  render(<ForkPanel sid="fixture-session" onChat={vi.fn()}/>)
  const nav=screen.getByRole('navigation',{name:'Разделы Liflex'})
  expect(display).toHaveBeenCalledOnce()
  expect(within(nav).getByRole('button',{name:'На разбор'})).toHaveAttribute('aria-pressed','true')
  fireEvent.click(within(nav).getByRole('button',{name:'Изменения'}))
  expect(await screen.findByDisplayValue('fixture.py')).toBeVisible()
  expect(screen.getByDisplayValue('fixture task')).toBeVisible()
  expect(screen.getByRole('checkbox',{name:'Повторять цикл каждые сутки'})).toBeChecked()
  await act(()=>refreshWindow(7,vi.fn()))
  const state=request.mock.calls.find(([op])=>op==='window_apply')?.[1].state
  expect(state).toEqual({format:1,changes:{drafts:{},picked:null},notes:{},panel:{
    open:true,tab:0,expanded:true,paths:'fixture.py',feedback:'fixture task',kind:'feedback',daily:true,
  }})
})

it('projects only navigation through handoff and does not hold updates after the private editor is hidden',async()=>{
  const request=vi.fn(async(op:string,payload:Data)=>{
    if(op==='snapshot')return snapshot()
    if(op==='badge')return {status:'ok',generation:7,count:0}
    if(op==='window_prepare')return {status:'ready',id:'fixture-ticket'}
    if(op==='window_apply')return {status:'busy'}
    if(op==='notes')return {status:'ok',notes:[]}
    if(op==='persona' && payload.action==='status')return {
      status:'ok',recipient:{provider:'fixture-host',model:'fixture-model',kind:'http',binding:'private-binding'},
      settings:{enabled:false,self_edit:false,generation:'private-generation'},authorized:false,project:true,
      knowledge:{enabled:false},
    }
    if(op==='persona' && payload.action==='list')return {
      status:'ok',snapshot:'private-snapshot',documents:{SOUL:{
        text:'Private original',revision:'private-revision',status:'ok',source:'owner',history:[],
      }},
    }
    return {status:'ok'}
  })
  vi.stubGlobal('liflex',{request})
  const {container}=render(<ForkPanel sid="fixture-session" onChat={vi.fn()}/>)
  container.querySelector('dialog')!.showModal=function(){this.open=true}
  fireEvent.click(screen.getByRole('button',{name:'Изменения'}))
  const nav=screen.getByRole('navigation',{name:'Разделы Liflex'})
  fireEvent.click(within(nav).getByRole('button',{name:'Личность'}))
  fireEvent.click(await screen.findByRole('button',{name:'Редактировать'}))
  fireEvent.change(screen.getByRole('textbox',{name:'Текст документа'}),{target:{value:'Private unsent text'}})
  const notify=vi.fn()
  await act(()=>refreshWindow(7,notify))
  expect(request.mock.calls.some(([op])=>op==='window_apply')).toBe(false)
  expect(notify).toHaveBeenLastCalledWith(expect.stringContaining('формы'))

  fireEvent.click(within(nav).getByRole('button',{name:'Изменения'}))
  expect(screen.queryByDisplayValue('Private unsent text')).not.toBeInTheDocument()
  await act(()=>refreshWindow(7,vi.fn()))
  const state=request.mock.calls.find(([op])=>op==='window_apply')?.[1].state
  expect(state).toEqual({format:1,changes:{drafts:{},picked:null},notes:{},
    panel:{open:true,tab:0,expanded:false,paths:'',feedback:'',kind:'order',daily:false}})
  expect(request.mock.calls.some(([op,payload])=>op==='persona' && payload.action==='edit')).toBe(false)

  fireEvent.click(within(nav).getByRole('button',{name:'Личность'}))
  await screen.findByText('Private original')
  await act(()=>refreshWindow(7,vi.fn()))
  const reopened=request.mock.calls.filter(([op])=>op==='window_apply').at(-1)?.[1].state
  expect(reopened).toEqual({format:1,changes:{drafts:{},picked:null},notes:{},
    panel:{open:true,tab:4,expanded:false,paths:'',feedback:'',kind:'order',daily:false}})
})
