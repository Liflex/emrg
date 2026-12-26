import {render, screen, fireEvent, within} from '@testing-library/react'
import {it, expect, vi} from 'vitest'
import {ChangesPanel} from './ChangesPanel'
import type {Card} from '../lib/forkProtocol'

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
