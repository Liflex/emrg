import {act, cleanup, fireEvent, render, screen, waitFor, within} from '@testing-library/react'
import {afterEach, beforeEach, expect, it, vi} from 'vitest'
import {PersonaPanel} from './PersonaPanel'
import type {Data,PersonaRecipient,PersonaStatus} from '../lib/forkProtocol'
import {DICTS} from '../lib/i18n'

const recipient:PersonaRecipient = {provider:'fixture-host', model:'fixture-model', kind:'http', binding:'fixture-binding-a'}
const status:PersonaStatus & {status:string; recipient:PersonaRecipient} = {
  status:'ok', recipient, settings:{enabled:false, self_edit:false, generation:'settings-a'},
  authorized:false, project:true,
  knowledge:{enabled:false, generation:'knowledge-a', store:'json', retriever:'terms',
    stores:['json','sqlite'], retrievers:['terms','cosine']},
}
const documents = {
  SOUL:{revision:'soul-a', text:'Current synthetic voice', status:'ok', source:'owner',
    history:[
      {revision:'soul-a', source:'owner', operation:'edit', at:'2026-12-27T00:00:00Z', reason:'Synthetic'},
      {revision:'soul-before', source:'agent', operation:'edit', at:'2026-12-26T00:00:00Z', reason:'Older fixture'},
    ]},
  USER:{revision:'user-a', text:'Synthetic owner preference', status:'ok', source:'owner', history:[]},
}
const knowledge = {
  status:'ok', snapshot:'records-a', conflicts:[],
  records:[{id:'date', revision:1, subject:'release', value:{date:'2027-01-08'}, source:'owner',
    reason:'Synthetic date', effective:true, recorded_at:1, effective_at:1, expires_at:null}],
}

beforeEach(()=>localStorage.setItem('emrg.locale','ru'))
afterEach(()=>{
  cleanup()
  vi.unstubAllGlobals()
  localStorage.clear()
})

function bridge(write: (payload:Data)=>unknown = ()=>({status:'ok'})) {
  let settings = status
  let view = {status:'ok', snapshot:'documents-a', documents}
  const request = vi.fn(async (_op:string, payload:Data, _rid:string)=>{
    if(payload.action === 'status') return settings
    if(payload.action === 'list') return payload.topic === 'knowledge' ? knowledge : view
    if(payload.action === 'history') return {
      status:'ok', snapshot:view.snapshot, entry:{revision:'soul-before', text:'Older synthetic voice'},
    }
    return write(payload)
  })
  vi.stubGlobal('liflex',{request})
  return {request, swapSettings:(next:typeof settings)=>{settings=next}, swapView:(next:typeof view)=>{view=next}}
}

it('discloses a specific recipient with the center off, pins consent, and never enables self-edit implicitly', async()=>{
  const {request} = bridge(()=>({status:'cancelled'}))
  render(<PersonaPanel section="persona" sid="fixture-session" disabled={false}/>)
  const enable = await screen.findByRole('button',{name:'Разрешить этому получателю'})
  expect(screen.getByText('fixture-host / fixture-model')).toBeVisible()
  expect(screen.queryByText('fixture-binding-a')).not.toBeInTheDocument()
  expect(screen.getByText(/SOUL, MEMORY, USER, TOOLS, PROJECT/)).toBeVisible()
  expect(screen.getByRole('checkbox',{name:'Разрешить агенту править свои документы'})).not.toBeChecked()
  expect(request.mock.calls.some(([,payload])=>payload.action === 'configure')).toBe(false)
  fireEvent.click(enable)
  await screen.findByText('Действие отменено.')
  expect(request).toHaveBeenCalledWith('persona',{
    action:'configure', sid:'fixture-session', enabled:true, self_edit:false,
    recipient, expected_generation:'settings-a',
  }, expect.any(String))
})

it('discards an old recipient and project view on session change', async()=>{
  const {request,swapSettings,swapView} = bridge()
  const panel = render(<PersonaPanel section="persona" sid="one" disabled={false}/>)
  await screen.findByText('Current synthetic voice')
  swapSettings({...status, recipient:{...recipient, model:'fixture-new', binding:'fixture-binding-b'}})
  swapView({status:'ok', snapshot:'documents-b', documents:{...documents, SOUL:{...documents.SOUL, text:'Other synthetic voice'}}})
  panel.rerender(<PersonaPanel section="persona" sid="two" disabled={false}/>)
  expect(screen.queryByText('Current synthetic voice')).not.toBeInTheDocument()
  await screen.findByText('Other synthetic voice')
  fireEvent.click(screen.getByRole('button',{name:'Разрешить этому получателю'}))
  expect(request).toHaveBeenCalledWith('persona',expect.objectContaining({
    sid:'two', recipient:expect.objectContaining({binding:'fixture-binding-b'}),
  }),expect.any(String))
})

it('keeps installation consent from silently granting project access or self-edit',async()=>{
  const {request,swapSettings} = bridge()
  swapSettings({...status,authorized:true,settings:{...status.settings,enabled:true,self_edit:true},
    authorization_scope:'installation'})
  const panel = render(<PersonaPanel section="knowledge" sid="fixture-session" disabled={false}/>)
  expect(await screen.findByRole('button',{name:'Включить поиск для модели'})).toBeDisabled()
  panel.rerender(<PersonaPanel section="persona" sid="fixture-session" disabled={false}/>)
  const allowProject = await screen.findByRole('button',{name:'Разрешить доступ к текущему проекту'})
  expect(screen.getByRole('checkbox',{name:'Разрешить агенту править свои документы'})).toBeDisabled()
  fireEvent.click(allowProject)
  expect(request).toHaveBeenCalledWith('persona',expect.objectContaining({
    enabled:true, self_edit:false, recipient, sid:'fixture-session',
  }),expect.any(String))
})

it('shows inherited editing and can revoke it without upgrading project access',async()=>{
  const inherited = {...status, authorized:true, authorization_scope:'installation' as const,
    settings:{enabled:true, self_edit:true, generation:'settings-a'}}
  const {request,swapSettings} = bridge(()=>{
    swapSettings({...inherited,settings:{...inherited.settings,self_edit:false,generation:'settings-b'}})
    return {status:'ok'}
  })
  swapSettings(inherited)
  render(<PersonaPanel section="persona" sid="fixture-session" disabled={false}/>)
  const toggle = await screen.findByRole('checkbox',{name:'Разрешить агенту править свои документы'})
  expect(toggle).toBeChecked()
  expect(toggle).toBeDisabled()
  fireEvent.click(screen.getByRole('button',{name:'Отозвать самоправку в общих документах'}))
  expect(request).toHaveBeenCalledWith('persona',{
    action:'configure', sid:'fixture-session', enabled:false, self_edit_only:true,
    recipient, expected_generation:'settings-a',
  },expect.any(String))
  await waitFor(()=>expect(toggle).not.toBeChecked())
  expect(screen.getByRole('button',{name:'Разрешить доступ к текущему проекту'})).toBeEnabled()
})

it('changes agent editing only on a deliberate action and revokes separately',async()=>{
  const {request,swapSettings} = bridge(payload=>{
    if(payload.enabled===false){
      swapSettings(status)
    }else{
      swapSettings({...status,authorized:true,settings:{enabled:true,self_edit:true,generation:'settings-b'},
        authorization_scope:'project'})
    }
    return {status:'ok'}
  })
  swapSettings({...status,authorized:true,settings:{...status.settings,enabled:true},authorization_scope:'project'})
  render(<PersonaPanel section="persona" sid="fixture-session" disabled={false}/>)
  const toggle = await screen.findByRole('checkbox',{name:'Разрешить агенту править свои документы'})
  expect(toggle).not.toBeChecked()
  fireEvent.click(toggle)
  await waitFor(()=>expect(toggle).toBeChecked())
  expect(request).toHaveBeenCalledWith('persona',{
    action:'configure', sid:'fixture-session', enabled:true, self_edit:true,
    recipient, expected_generation:'settings-a',
  },expect.any(String))
  fireEvent.click(screen.getByRole('button',{name:'Выключить центр личности'}))
  expect(request).toHaveBeenCalledWith('persona',{
    action:'configure', sid:'fixture-session', enabled:false, expected_generation:'settings-b',
  },expect.any(String))
  await waitFor(()=>expect(toggle).not.toBeChecked())
})

it('requires an explicit USER decision and stops on a stale draft',async()=>{
  const {request,swapView} = bridge()
  render(<PersonaPanel section="persona" sid={null} disabled={false}/>)
  const doc = await screen.findByRole('combobox',{name:'Документ'})
  fireEvent.change(doc,{target:{value:'USER'}})
  fireEvent.click(screen.getByRole('button',{name:'Редактировать'}))
  fireEvent.change(screen.getByRole('textbox',{name:'Текст документа'}),{target:{value:'Synthetic draft'}})
  fireEvent.change(screen.getByRole('textbox',{name:'Причина изменения'}),{target:{value:'Synthetic correction'}})
  const confirm = screen.getByRole('button',{name:'Подтвердить изменение USER'})
  expect(confirm).toBeEnabled()
  expect(request.mock.calls.some(([,payload])=>payload.action === 'edit')).toBe(false)

  swapView({status:'ok', snapshot:'documents-b', documents:{...documents, USER:{...documents.USER, revision:'user-b'}}})
  act(()=>window.dispatchEvent(new Event('liflex-models-changed')))
  await screen.findByText('Данные изменились. Сверьте текущую редакцию и начните правку заново.')
  expect(confirm).toBeDisabled()
  fireEvent.click(confirm)
  expect(request.mock.calls.some(([,payload])=>payload.action === 'edit')).toBe(false)
})

it('loads the selected historical text before restoring it as a new edition',async()=>{
  const {request} = bridge()
  render(<PersonaPanel section="persona" sid="fixture-session" disabled={false}/>)
  fireEvent.click(await screen.findByText('История редакций'))
  const old = screen.getByText('Older fixture').closest('li')!
  fireEvent.click(within(old).getByRole('button',{name:'Посмотреть редакцию'}))
  await screen.findByText('Older synthetic voice')
  expect(request).toHaveBeenCalledWith('persona',{
    action:'history',sid:'fixture-session',document:'SOUL',revision:'soul-before',expected_snapshot:'documents-a',
  })
  fireEvent.change(screen.getByRole('textbox',{name:'Причина изменения'}),{target:{value:'Synthetic restoration'}})
  fireEvent.click(screen.getByRole('button',{name:'Восстановить эту редакцию'}))
  expect(request).toHaveBeenCalledWith('persona',{
    action:'revert', sid:'fixture-session', document:'SOUL', target_revision:'soul-before',
    expected_revision:'soul-a', expected_snapshot:'documents-a', reason:'Synthetic restoration',
  }, expect.any(String))
})

it('allows a document save only after its text changes',async()=>{
  const {request} = bridge(()=>({status:'cancelled'}))
  render(<PersonaPanel section="persona" sid="fixture-session" disabled={false}/>)
  fireEvent.click(await screen.findByRole('button',{name:'Редактировать'}))
  fireEvent.change(screen.getByRole('textbox',{name:'Причина изменения'}),{target:{value:'Synthetic reason'}})
  const save = screen.getByRole('button',{name:'Сохранить редакцию'})
  const text = screen.getByRole('textbox',{name:'Текст документа'})
  expect(save).toBeDisabled()
  fireEvent.submit(save.closest('form')!)
  expect(request.mock.calls.some(([,payload])=>payload.action === 'edit')).toBe(false)
  fireEvent.change(text,{target:{value:'Changed synthetic voice'}})
  expect(save).toBeEnabled()
  fireEvent.change(text,{target:{value:'Current synthetic voice'}})
  expect(save).toBeDisabled()
})

it('pins the displayed USER text and retains the local draft if the native decision is cancelled',async()=>{
  const {request} = bridge(()=>({status:'cancelled'}))
  render(<PersonaPanel section="persona" sid="fixture-session" disabled={false}/>)
  fireEvent.change(await screen.findByRole('combobox',{name:'Документ'}),{target:{value:'USER'}})
  fireEvent.click(screen.getByRole('button',{name:'Редактировать'}))
  fireEvent.change(screen.getByRole('textbox',{name:'Текст документа'}),{target:{value:'Synthetic draft'}})
  fireEvent.change(screen.getByRole('textbox',{name:'Причина изменения'}),{target:{value:'Synthetic correction'}})
  fireEvent.click(screen.getByRole('button',{name:'Подтвердить изменение USER'}))
  await screen.findByText('Действие отменено.')
  expect(request).toHaveBeenCalledWith('persona',{
    action:'edit', sid:'fixture-session', document:'USER', text:'Synthetic draft', reason:'Synthetic correction',
    expected_revision:'user-a', expected_snapshot:'documents-a',
  },expect.any(String))
  expect(screen.getByRole('textbox',{name:'Текст документа'})).toHaveValue('Synthetic draft')
})

it('shows affected editions before erasure and submits the pinned cascade',async()=>{
  const {request} = bridge(payload=>payload.preview==='erase' ? {
    status:'ok', snapshot:'documents-a', erasure:'plan-a', affected:[
      {document:'SOUL', revisions:['soul-before','soul-a'], removes_current:true},
      {document:'USER', revisions:['user-a'], removes_current:true},
    ],
  } : {status:'cancelled'})
  render(<PersonaPanel section="persona" sid="fixture-session" disabled={false}/>)
  fireEvent.click(await screen.findByRole('button',{name:'Забыть документ'}))
  const form = (await screen.findAllByText('user-a')).find(node=>node.closest('form'))!.closest('form')!
  expect(within(form).getAllByText(/Текущая редакция будет удалена/)).toHaveLength(2)
  expect(request).toHaveBeenCalledWith('persona',{
    action:'get', preview:'erase', sid:'fixture-session', document:'SOUL',
    expected_revision:'soul-a', expected_snapshot:'documents-a',
  })
  fireEvent.change(within(form).getByRole('textbox',{name:'Причина изменения'}),{target:{value:'Synthetic erasure'}})
  fireEvent.click(within(form).getByRole('button',{name:'Забыть документ'}))
  expect(request).toHaveBeenCalledWith('persona',{
    action:'erase', sid:'fixture-session', document:'SOUL', reason:'Synthetic erasure',
    expected_revision:'soul-a', expected_snapshot:'documents-a', expected_erasure:'plan-a',
  },expect.any(String))
  await screen.findByText('Действие отменено.')
})

it('does not open an erasure decision when the preview is stale',async()=>{
  const {request} = bridge(payload=>payload.preview==='erase' ? {
    status:'ok', snapshot:'documents-b', erasure:'plan-b', affected:[
      {document:'SOUL', revisions:['soul-b'], removes_current:true},
    ],
  } : {status:'ok'})
  render(<PersonaPanel section="persona" sid="fixture-session" disabled={false}/>)
  fireEvent.click(await screen.findByRole('button',{name:'Забыть документ'}))
  await screen.findByRole('alert')
  expect(screen.queryByRole('textbox',{name:'Причина изменения'})).not.toBeInTheDocument()
  expect(request.mock.calls.some(([,payload])=>payload.action === 'erase')).toBe(false)
})

it('keeps store transfer, retrieval selection, and retrieval permission separate', async()=>{
  const {request,swapSettings} = bridge()
  swapSettings({...status,authorized:true,settings:{...status.settings,enabled:true},authorization_scope:'project'})
  render(<PersonaPanel section="knowledge" sid="fixture-session" disabled={false}/>)
  fireEvent.change(await screen.findByRole('combobox',{name:'Хранилище'}),{target:{value:'sqlite'}})
  const configure = ()=>request.mock.calls.filter(([,payload])=>payload.action==='configure').map(([,payload])=>payload)
  expect(configure()).toEqual([])
  fireEvent.click(screen.getByRole('button',{name:'Сменить хранилище'}))
  await screen.findByText('Сохранено.')
  fireEvent.change(screen.getByRole('combobox',{name:'Поиск'}),{target:{value:'cosine'}})
  fireEvent.click(screen.getByRole('button',{name:'Сменить поиск'}))
  await screen.findByText('Сохранено.')
  fireEvent.click(screen.getByRole('button',{name:'Включить поиск для модели'}))
  expect(configure()).toEqual([
    {action:'configure', topic:'knowledge', sid:'fixture-session', expected_generation:'knowledge-a', store:'sqlite'},
    {action:'configure', topic:'knowledge', sid:'fixture-session', expected_generation:'knowledge-a', retriever:'cosine'},
    {action:'configure', topic:'knowledge', sid:'fixture-session', expected_generation:'knowledge-a',
      expected_persona_generation:'settings-a', enabled:true, recipient},
  ])
  swapSettings({...status,authorized:true,settings:{...status.settings,enabled:true},authorization_scope:'project',
    knowledge:{...status.knowledge,enabled:true,generation:'knowledge-b'}})
  act(()=>window.dispatchEvent(new Event('liflex-models-changed')))
  fireEvent.click(await screen.findByRole('button',{name:'Выключить поиск для модели'}))
  expect(configure().at(-1)).toEqual({
    action:'configure', topic:'knowledge', sid:'fixture-session', expected_generation:'knowledge-b', enabled:false,
  })
})

it('browses and edits structured records with retrieval off and confirms erasure separately',async()=>{
  const {request} = bridge()
  render(<PersonaPanel section="knowledge" sid="fixture-session" disabled={false}/>)
  fireEvent.click(await screen.findByText('release'))
  expect(screen.getByText(/"date": "2027-01-08"/)).toBeVisible()
  fireEvent.click(screen.getByRole('button',{name:'Исправить запись'}))
  const value = screen.getByRole('textbox',{name:'Значение (JSON)'})
  fireEvent.change(value,{target:{value:'{broken'}})
  fireEvent.change(screen.getByRole('textbox',{name:'Причина изменения'}),{target:{value:'Synthetic correction'}})
  fireEvent.click(screen.getByRole('button',{name:'Сохранить запись'}))
  expect(screen.getByText('Проверьте значения полей.')).toBeVisible()
  expect(request.mock.calls.some(([,payload])=>payload.action === 'edit')).toBe(false)
  fireEvent.change(value,{target:{value:'{"date":"2027-01-12"}'}})
  fireEvent.click(screen.getByRole('button',{name:'Сохранить запись'}))
  expect(request).toHaveBeenCalledWith('persona',{
    action:'edit', topic:'knowledge', sid:'fixture-session', id:'date', subject:'release',
    expected_revision:1, expected_snapshot:'records-a', value:{date:'2027-01-12'}, reason:'Synthetic correction',
    effective_at:1, expires_at:null,
  },expect.any(String))
  await screen.findByText('Сохранено.')
  fireEvent.click(screen.getByRole('button',{name:'Удалить запись'}))
  expect(request.mock.calls.some(([,payload])=>payload.action === 'erase')).toBe(false)
  fireEvent.click(screen.getByRole('button',{name:'Удалить и забыть'}))
  expect(request).toHaveBeenCalledWith('persona',{
    action:'erase', topic:'knowledge', sid:'fixture-session', id:'date',
    expected_revision:1, expected_snapshot:'records-a',
  },expect.any(String))
})

it('adds a local record without changing retrieval or inventing a project scope',async()=>{
  const {request} = bridge()
  render(<PersonaPanel section="knowledge" sid={null} disabled={false}/>)
  fireEvent.click(await screen.findByRole('button',{name:'Добавить запись'}))
  fireEvent.change(screen.getByRole('textbox',{name:'Тема'}),{target:{value:'Synthetic deadline'}})
  fireEvent.change(screen.getByRole('textbox',{name:'Значение'}),{target:{value:'2027-01-12'}})
  fireEvent.change(screen.getByRole('textbox',{name:'Причина изменения'}),{target:{value:'Synthetic fixture'}})
  fireEvent.click(screen.getByRole('button',{name:'Сохранить запись'}))
  expect(request).toHaveBeenCalledWith('persona',{
    action:'edit', topic:'knowledge', expected_snapshot:'records-a', subject:'Synthetic deadline',
    value:'2027-01-12', reason:'Synthetic fixture',
  },expect.any(String))
  expect(request.mock.calls.some(([,payload])=>payload.action === 'configure')).toBe(false)
})

it('translates every persona and fork-tab key with equivalent interpolation',()=>{
  const keys=(lang:keyof typeof DICTS)=>Object.keys(DICTS[lang]).filter(k=>/^(persona\.|forkTabs\.)/.test(k)).sort()
  expect(keys('ru').length).toBeGreaterThan(20)
  for(const lang of ['en','zh'] as const){
    expect(keys(lang)).toEqual(keys('ru'))
    for(const key of keys('ru')){
      const placeholders=(value:string)=>value.match(/\{\w+\}/g)?.sort() ?? []
      expect(placeholders(DICTS[lang][key])).toEqual(placeholders(DICTS.ru[key]))
    }
  }
})
