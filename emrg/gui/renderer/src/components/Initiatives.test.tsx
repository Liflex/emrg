import {cleanup, render, screen, fireEvent, waitFor, within} from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {afterEach, beforeEach, it, expect, vi} from 'vitest'
import {Initiatives} from './Initiatives'
import type {InitiativeStatus} from '../lib/forkProtocol'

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

const initiative:InitiativeStatus = {
  mode:'off', directions:[], routes:[], available:['fixture / alpha','fixture / beta'],
  route_snapshot:'shown',
  background:'fixture / alpha', calls:2, tokens:1200, paused:false, reason:'off',
  jobs:{waiting:1}, limits:{calls:20,tokens:100000,idle_seconds:300,interval_seconds:21600,
    variant_seconds:900,variants:2,candidates:1}, observations:[],
}

it('jumps to notes and diagnostics without losing an unsent draft', async()=>{
  const send=vi.fn().mockResolvedValue({status:'ok',notes:[]})
  const withObservations={...initiative,observations:[{id:'sample',source:'gui',component:'window',
    operation:'restore',outcome:'error',version:'abcdef0',episodes:2,repeats:5,operations:3,gap:true}]}
  render(<Initiatives sid={null} send={send} onChat={vi.fn()} initiative={withObservations}/>)
  await screen.findByText('Поручений пока нет')
  const input=screen.getByRole('textbox',{name:'Что разобрать позже?'})
  const notes=screen.getByRole('button',{name:'К поручениям'})
  fireEvent.click(notes)
  expect(input).toHaveFocus()
  fireEvent.change(input,{target:{value:'Локальный черновик'}})
  fireEvent.click(screen.getByRole('button',{name:'К диагностике'}))
  const summary=screen.getByText('Локальные наблюдения · 1')
  expect(summary).toHaveFocus()
  expect(summary.closest('details')).toHaveAttribute('open')
  fireEvent.click(notes)
  expect(input).toHaveFocus()
  expect(input).toHaveValue('Локальный черновик')
  expect(send.mock.calls.map(([,payload])=>payload.action)).toEqual(['list'])
})

it('discloses limits and sends only explicitly selected directions and allowed routes',async()=>{
  const user=userEvent.setup()
  const send=vi.fn().mockResolvedValue({status:'ok',notes:[],initiative})
  render(<Initiatives sid={null} send={send} onChat={vi.fn()} initiative={initiative}/>)
  const panel=within(screen.getByRole('region',{name:'Инициативы'}))
  const save=panel.getByRole('button',{name:'Сохранить настройки инициатив'})
  expect(panel.getByRole('combobox',{name:'Режим инициатив'})).toHaveValue('off')
  expect(panel.getByText('Вызовы сегодня · 2 / 20')).toBeInTheDocument()
  expect(panel.getByText('Фоновая модель · fixture / alpha')).toBeInTheDocument()
  expect(send.mock.calls.map(call=>call[0])).toEqual(['notes'])
  await user.selectOptions(panel.getByRole('combobox',{name:'Режим инициатив'}),'auto')
  expect(save).toBeDisabled()
  await user.click(panel.getByRole('checkbox',{name:'Дефекты'}))
  expect(save).toBeDisabled()
  await user.click(panel.getByRole('checkbox',{name:'fixture / beta'}))
  save.focus()
  await user.keyboard('{Enter}')
  expect(send).toHaveBeenCalledWith('initiative',{
    action:'configure',mode:'auto',directions:['defect'],routes:['fixture / beta'],route_snapshot:'shown',
  },expect.any(String))
})

it('requires a new route selection when the recipient changes under the same label',()=>{
  const send=vi.fn().mockResolvedValue({status:'ok',notes:[]})
  const configured:InitiativeStatus={...initiative,mode:'auto',directions:['defect'],
    routes:['fixture / alpha'],routes_confirmed:true}
  const panel=(status:InitiativeStatus)=><Initiatives sid={null} active={false} send={send}
    onChat={vi.fn()} initiative={status}/>
  const view=render(panel(configured))
  const route=()=>screen.getByRole('checkbox',{name:'fixture / alpha'})
  expect(route()).toBeChecked()
  view.rerender(panel({...configured,reason:'profile',route_snapshot:'replacement',routes_confirmed:false}))
  expect(route()).not.toBeChecked()
  expect(screen.getByRole('button',{name:'Сохранить настройки инициатив'})).toBeDisabled()
  expect(send).not.toHaveBeenCalled()
})

it('shows a budget wait and local observation gaps, with Stop, resume and explicit disable',async()=>{
  const running:InitiativeStatus={...initiative,mode:'auto',directions:['defect'],routes:['fixture / alpha'],
    paused:true,reason:'budget',observations:[{id:'sample',source:'gui',component:'window',operation:'restore',
      outcome:'error',version:'abcdef0',episodes:2,repeats:5,operations:3,gap:true}]}
  const send=vi.fn().mockResolvedValue({status:'ok',notes:[],initiative:running})
  const renderPanel=(status:InitiativeStatus)=>
    <Initiatives sid={null} send={send} onChat={vi.fn()} initiative={status}/>
  const view=render(renderPanel(running))
  expect(screen.getByText('Дневной лимит исчерпан')).toBeInTheDocument()
  expect(screen.getByText('Эпизоды: 2 · Повторы: 5 · Операции: 3')).toBeInTheDocument()
  expect(screen.getByText('Есть пробел в данных')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:'Стоп'}))
  await waitFor(()=>expect(send).toHaveBeenCalledWith('initiative',{action:'stop'},expect.any(String)))
  view.rerender(renderPanel({...running,reason:'authority_stopped'}))
  expect(screen.getByRole('button',{name:'Возобновить'})).toBeDisabled()
  view.rerender(renderPanel({...running,reason:'stopped'}))
  await waitFor(()=>expect(screen.getByRole('button',{name:'Возобновить'})).toBeEnabled())
  fireEvent.click(screen.getByRole('button',{name:'Возобновить'}))
  await waitFor(()=>expect(send).toHaveBeenCalledWith('initiative',{action:'resume'},expect.any(String)))
  await waitFor(()=>expect(screen.getByRole('button',{name:'Выключить инициативы'})).toBeEnabled())
  fireEvent.click(screen.getByRole('button',{name:'Выключить инициативы'}))
  expect(send).toHaveBeenCalledWith('initiative',{
    action:'configure',mode:'off',directions:[],routes:[],
  },expect.any(String))
})

it.each([
  ['en','Initiatives','Initiative mode','Off','Refresh status'],
  ['zh','自主研究','自主研究模式','关闭','刷新状态'],
])('localizes accessible controls in %s',(locale,title,mode,off,refresh)=>{
  localStorage.setItem('emrg.locale',locale)
  render(<Initiatives sid={null} active={false} send={vi.fn()} onChat={vi.fn()} initiative={initiative}/>)
  const panel=within(screen.getByRole('region',{name:title}))
  expect(panel.getByRole('combobox',{name:mode})).toHaveDisplayValue(off)
  expect(panel.getByRole('button',{name:refresh})).toBeEnabled()
})

it.each([
  ['ru','Локальные наблюдения','Самопроверка','Расход за 24 часа','Личность',
    'Нарушена проверяемая гарантия','Недоступно','Самоанализ','Отмена','Повторная доставка','Настройки сеанса','Откат истории'],
  ['en','Local observations','Self-check','24-hour usage','Persona','Behavior check failed','Unavailable',
    'Reflection','Cancellation','Redelivery','Session settings','History rewind'],
  ['zh','本地观察','自检','24 小时用量','个人资料','行为检查失败','不可用','反思','取消','重复投递','会话设置','历史回退'],
])('shows self-check regression and unavailable as distinct observation rows in %s',
  (locale,title,component,usage,persona,regression,unavailable,reflection,cancellation,replay,settings,rewind)=>{
    localStorage.setItem('emrg.locale',locale)
    const row={source:'app',component:'self_check',version:'abcdef0',episodes:1,repeats:0,operations:1,gap:false}
    const observations:NonNullable<InitiativeStatus['observations']>=[
      {...row,id:'1',operation:'usage_24h',outcome:'regression'},
      {...row,id:'2',operation:'persona_history',outcome:'unavailable'},
      {...row,id:'3',operation:'persona_revert',outcome:'regression'},
      {...row,id:'4',operation:'reflection_off',outcome:'regression'},
      {...row,id:'5',operation:'cancel_scope',outcome:'unavailable'},
      {...row,id:'6',operation:'task_replay',outcome:'regression'},
      {...row,id:'7',operation:'session_settings',outcome:'regression'},
      {...row,id:'8',operation:'history_rewind',outcome:'regression'},
    ]
    const status:InitiativeStatus={...initiative,mode:'local',observations}
    render(<Initiatives sid={null} active={false} send={vi.fn()} onChat={vi.fn()} initiative={status}/>)
    const summary=screen.getByText(title+' · '+observations.length)
    fireEvent.click(summary)
    const details=summary.parentElement as HTMLDetailsElement
    expect(details.open).toBe(true)
    const rows=within(details).getAllByRole('listitem')
    expect(rows).toHaveLength(observations.length)
    expect(rows[0]).toHaveTextContent(component+' · '+usage)
    expect(rows[0]).toHaveTextContent(regression)
    expect(rows[1]).toHaveTextContent(component+' · '+persona)
    expect(rows[1]).toHaveTextContent(unavailable)
    expect(rows[2]).toHaveTextContent(component+' · '+persona)
    expect(rows[2]).toHaveTextContent(regression)
    expect(rows[2]).not.toHaveTextContent('persona_revert')
    expect(rows[3]).toHaveTextContent(component+' · '+reflection)
    expect(rows[4]).toHaveTextContent(component+' · '+cancellation)
    expect(rows[4]).toHaveTextContent(unavailable)
    expect(rows[5]).toHaveTextContent(component+' · '+replay)
    expect(rows[6]).toHaveTextContent(component+' · '+settings)
    expect(rows[6]).toHaveTextContent(regression)
    expect(rows[6]).not.toHaveTextContent('session_settings')
    expect(rows[7]).toHaveTextContent(component+' · '+rewind)
    expect(rows[7]).toHaveTextContent(regression)
    expect(rows[7]).not.toHaveTextContent('history_rewind')
})

it.each([
  {locale:'ru',title:'Локальные наблюдения',component:'Хранилище чата',error:'Ошибка',labels:[
    'Просмотр истории чата','Очистка истории чата','Сохранение истории ввода',
    'Чтение истории ввода','Запись в очередь запросов',
  ]},
  {locale:'en',title:'Local observations',component:'Chat storage',error:'Error',labels:[
    'View chat history','Clear chat history','Save input history','Read input history','Write to the request queue',
  ]},
  {locale:'zh',title:'本地观察',component:'聊天存储',error:'错误',labels:[
    '查看聊天记录','清空聊天记录','保存输入历史','读取输入历史','写入请求队列',
  ]},
])('shows localized chat storage errors in $locale',({locale,title,component,error,labels})=>{
  localStorage.setItem('emrg.locale',locale)
  const operations=['history_view','history_clear','recall_save','recall_list','inbox_write']
  const observations:NonNullable<InitiativeStatus['observations']>=operations.map((operation,index)=>({
    id:String(index),source:'app',component:'storage',operation,outcome:'error',version:'abcdef0',
    episodes:1,repeats:0,operations:1,gap:false,
  }))
  const status:InitiativeStatus={...initiative,mode:'local',observations}
  render(<Initiatives sid={null} active={false} send={vi.fn()} onChat={vi.fn()} initiative={status}/>)
  const summary=screen.getByText(title+' · '+observations.length)
  fireEvent.click(summary)
  const rows=within(summary.parentElement as HTMLDetailsElement).getAllByRole('listitem')
  expect(rows).toHaveLength(operations.length)
  rows.forEach((row,index)=>{
    expect(row).toHaveTextContent(component+' · '+labels[index]+' · '+error)
    expect(row).not.toHaveTextContent(operations[index])
  })
})
