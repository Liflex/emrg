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
