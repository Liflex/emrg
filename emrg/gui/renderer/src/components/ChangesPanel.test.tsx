import {render, screen, fireEvent, within, waitFor} from '@testing-library/react'
import {afterEach, beforeEach, it, expect, vi} from 'vitest'
import {ChangesPanel} from './ChangesPanel'
import type {Card} from '../lib/forkProtocol'

beforeEach(()=>localStorage.setItem('emrg.locale','ru'))
afterEach(()=>localStorage.clear())

it('pins the displayed revision and an explicit omission',()=>{
  const decide=vi.fn().mockResolvedValue({status:'checking'})
  const c={id:'a',rev:1,version:3,state:'review',summary:'patch',base:'abab',checks:{ok:true},
    paths:['a.py','b.py'],comments:[],modules:[],risks:[],blockers:[],permissions:[]} as unknown as Card
  render(<ChangesPanel cards={[c]} selected="a" decide={decide}/>)
  expect(screen.getByText('Принять с условием')).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Комментарий'),{target:{value:'omit'}})
  fireEvent.click(screen.getByLabelText('a.py'))
  fireEvent.click(screen.getByText('Принять с условием'))
  expect(decide).toHaveBeenCalledWith('a',1,3,'condition','omit',{omit:['a.py']})
})

it('retains a draft for the same revision and rechecks without submitting it',()=>{
  const decide=vi.fn().mockResolvedValue({status:'rechecking'})
  const c={id:'a',rev:1,version:2,state:'review',summary:'patch',base:'abab',checks:{ok:true},
    paths:['demo.py'],comments:[],modules:[],risks:[],blockers:[],permissions:[]} as unknown as Card
  const view=(card:Card)=><ChangesPanel cards={[card]} selected="a" background={false} decide={decide}/>
  const {rerender}=render(view(c))
  fireEvent.change(screen.getByLabelText('Комментарий'),{target:{value:'draft'}})
  expect(screen.getByText('На доработку')).toBeDisabled()
  const changed={...c,version:3,checks:{},blockers:['modules_changed'],can_recheck:true}
  rerender(view(changed))
  expect(screen.getByLabelText('Комментарий')).toHaveValue('draft')
  expect(screen.getByText('Принять')).toBeDisabled()
  fireEvent.click(screen.getByText('Проверить заново'))
  expect(decide).toHaveBeenCalledWith('a',1,3,'recheck','',undefined)
  rerender(view({...c,rev:2,version:4}))
  expect(screen.getByLabelText('Комментарий')).toHaveValue('')
  rerender(view({...c,source:'upstream',rev:3,version:5,attention:['network'],checks:{ok:false},
    commits:['123 message'],commit_count:1,dependencies:{prior:['extra.py']}}))
  expect(screen.getByText(/новые сетевые адреса/)).toBeInTheDocument()
  expect(screen.getByText(/extra.py/)).toBeInTheDocument()
  expect(screen.getByText('Принять')).toBeDisabled()
  expect(screen.queryByText('На доработку')).toBeNull()
  rerender(view({...c,rev:3,version:5,conflicts:['history_changed'],blockers:['history_changed']}))
  expect(screen.queryByText('Принять')).toBeNull()
  fireEvent.click(screen.getByText('Пропустить и сравнивать от этой версии'))
  expect(decide).toHaveBeenCalledWith('a',3,5,'skip_history','',undefined)
})

it('displays the full advisory upstream review as text without opening protected actions',()=>{
  const decide=vi.fn().mockResolvedValue({status:'ok'})
  const review='Проверена настройка.\n<b>Проверить запуск.</b>\nПоследний вывод.'
  const card:Card={id:'a',rev:1,version:3,source:'upstream',state:'review',summary:'Обновление',base:'abab',
    checks:{ok:false},paths:['a.py','b.py'],diff:'+ upstream change',previous_diff:'',dialog:'main',
    comments:[],modules:[],risks:[],blockers:['integration_review'],permissions:[],applications:0,
    attention:['startup'],agent_review:review,review_model:'test-model',review_partial:true}
  const view=(c:Card)=><ChangesPanel cards={[c]} selected="a" decide={decide}/>
  const {rerender}=render(view(card))
  const advisory=within(screen.getByRole('region',{name:'Разбор обновлений агентом'}))
  expect(advisory.getByText('Модель · test-model')).toBeInTheDocument()
  expect(advisory.getByText('Частичный разбор')).toBeInTheDocument()
  expect(advisory.getByText(/Последний вывод/).textContent).toBe(review)
  expect(advisory.getByText(/Решение о применении остаётся за вами/)).toBeInTheDocument()
  expect(screen.getByText('+ upstream change')).toBeVisible()
  expect(screen.getByRole('button',{name:'Принять'})).toBeDisabled()
  expect(screen.queryByRole('button',{name:'Принять с условием'})).toBeNull()

  rerender(view({...card,review_partial:false}))
  expect(screen.queryByText('Частичный разбор')).toBeNull()
  expect(screen.getByText(/Последний вывод/)).toBeInTheDocument()
  rerender(view({...card,conflicts:['history_changed'],blockers:['history_changed']}))
  expect(screen.getByRole('button',{name:'Пропустить и сравнивать от этой версии'})).toBeEnabled()
  expect(screen.queryByRole('button',{name:'Принять'})).toBeNull()
  expect(decide).not.toHaveBeenCalled()
})

const initiative:Card={id:'i',source:'initiative',rev:2,version:5,state:'review',
  summary:'Восстановление поручения',base:'abc123',checks:{ok:true,independent:true},
  paths:['one.py','two.py'],diff:'+ patch',previous_diff:'',dialog:'',
  comments:[],modules:[],risks:['Формат записей'],blockers:[],permissions:['one.py'],applications:0,
  proof:{ready:true,revision:'reviewed-revision',reason:'independent_automatic_pass',dissent:[]},
  evidence:{checks:['terminal_state_controls'],cost:{calls:4,tokens:2000}},
}

it('resubmits file omissions for review and accepts only a separately checked revision',async()=>{
  const decide=vi.fn().mockResolvedValueOnce({status:'rechecking'}).mockResolvedValueOnce({status:'accepted'})
  const view=(c:Card)=><ChangesPanel cards={[c]} selected="i" decide={decide} generation={9}/>
  const {rerender}=render(view(initiative))
  expect(screen.getByText('Контроль закрытых поручений')).toBeInTheDocument()
  expect(screen.getByText('Поколение окна · 9')).toBeInTheDocument()
  expect(screen.getByText('Вызовы: 4 · Токены: 2000')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Комментарий'),{target:{value:'Оставить один файл'}})
  expect(screen.getByRole('button',{name:'Принять с условием'})).toBeDisabled()
  fireEvent.click(screen.getByLabelText('two.py'))
  expect(screen.getByRole('button',{name:'Принять редакцию'})).toBeDisabled()
  expect(screen.getByText(/потребует отдельного решения/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:'Принять с условием'}))
  expect(decide).toHaveBeenCalledWith('i',2,5,'condition','Оставить один файл',{omit:['two.py']})
  rerender(view({...initiative,version:6,state:'rechecking',checks:{}}))
  expect(screen.queryByRole('button',{name:'Принять редакцию'})).toBeNull()
  rerender(view({...initiative,rev:3,version:7,paths:['one.py'],proof:{...initiative.proof!,ready:false}}))
  expect(screen.getByRole('button',{name:'Принять редакцию'})).toBeDisabled()
  rerender(view({...initiative,rev:3,version:8,paths:['one.py']}))
  fireEvent.click(screen.getByRole('button',{name:'Принять редакцию'}))
  await waitFor(()=>expect(decide).toHaveBeenLastCalledWith('i',3,8,'accept','',undefined))
})

it('requests a one-file revision with a comment and exposes no partial acceptance',async()=>{
  const decide=vi.fn().mockResolvedValue({status:'rechecking'})
  render(<ChangesPanel cards={[{...initiative,paths:['one.py']}]} selected="i" decide={decide}/>)
  expect(screen.queryByRole('button',{name:'Принять с условием'})).toBeNull()
  expect(screen.queryByRole('checkbox')).toBeNull()
  const revise=screen.getByRole('button',{name:'Доработать'})
  expect(revise).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Комментарий'),{target:{value:'Уточнить проверку'}})
  fireEvent.click(revise)
  expect(decide).toHaveBeenCalledExactlyOnceWith('i',2,5,'revise','Уточнить проверку',undefined)
  await waitFor(()=>expect(screen.getByLabelText('Комментарий')).toHaveValue(''))
})

it('locks stale decisions until the owner reopens the current card and preserves the draft',async()=>{
  const decide=vi.fn().mockResolvedValueOnce({status:'stale'}).mockResolvedValueOnce({status:'deferred'})
  const refresh=vi.fn().mockResolvedValue(true)
  const view=(c:Card)=><ChangesPanel cards={[c]} selected="i" decide={decide} refresh={refresh}/>
  const {rerender}=render(view(initiative))
  fireEvent.change(screen.getByLabelText('Комментарий'),{target:{value:'Проверить ещё раз'}})
  fireEvent.click(screen.getByRole('button',{name:'Доработать'}))
  const reopen=await screen.findByRole('button',{name:'Открыть актуальную редакцию'})
  expect(screen.getByRole('button',{name:'Принять редакцию'})).toBeDisabled()
  rerender(view({...initiative,version:6}))
  expect(screen.getByRole('button',{name:'Отложить'})).toBeDisabled()
  expect(screen.getByLabelText('Комментарий')).toHaveValue('Проверить ещё раз')
  fireEvent.click(reopen)
  await waitFor(()=>expect(screen.getByRole('button',{name:'Отложить'})).toBeEnabled())
  fireEvent.click(screen.getByRole('button',{name:'Отложить'}))
  expect(decide.mock.calls).toEqual([
    ['i',2,5,'revise','Проверить ещё раз',undefined],
    ['i',2,6,'defer','Проверить ещё раз',undefined],
  ])
})

it('rejects the exact revision and never enables protected or redacted candidates',()=>{
  const decide=vi.fn().mockResolvedValue({status:'rejected'})
  const view=(c:Card)=><ChangesPanel cards={[c]} selected="i" decide={decide}/>
  const {rerender}=render(view({...initiative,blockers:['initiative_protection']}))
  expect(screen.getByRole('button',{name:'Принять редакцию'})).toBeDisabled()
  fireEvent.click(screen.getByRole('button',{name:'Отклонить'}))
  expect(decide).toHaveBeenCalledWith('i',2,5,'reject','',undefined)
  rerender(view({...initiative,rev:3,version:6,redacted:true}))
  expect(screen.getByRole('button',{name:'Принять редакцию'})).toBeDisabled()
})

it('blocks acceptance when the checked generation or initiative permission changes',()=>{
  const decide=vi.fn()
  const checked={...initiative,checked_generation:9}
  const view=(generation:number,allowed=true)=>
    <ChangesPanel cards={[checked]} selected="i" decide={decide} generation={generation} initiativeAllowed={allowed}/>
  const {rerender}=render(view(9))
  const accept=screen.getByRole('button',{name:'Принять редакцию'})
  expect(accept).toBeEnabled()
  rerender(view(10))
  expect(accept).toBeDisabled()
  rerender(view(9,false))
  expect(accept).toBeDisabled()
  expect(screen.getByRole('button',{name:'Отклонить'})).toBeEnabled()
  expect(decide).not.toHaveBeenCalled()
})
