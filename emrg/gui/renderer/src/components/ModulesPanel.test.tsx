import {render,screen} from '@testing-library/react'
import {it,expect} from 'vitest'
import {ModulesPanel} from './ModulesPanel'
it('allows a core with no modules',()=>{
 render(<ModulesPanel/>)
 expect(screen.getByText('Нет установленных модулей')).toBeInTheDocument()
})
