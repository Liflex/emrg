import {render, screen, fireEvent} from '@testing-library/react'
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
