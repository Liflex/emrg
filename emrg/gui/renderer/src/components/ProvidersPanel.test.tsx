import {render, screen} from '@testing-library/react'
import {it, expect} from 'vitest'
import {ProvidersPanel} from './ProvidersPanel'
it('protects the blank key and separates background selection',()=>{
  render(<ProvidersPanel/>)
  expect(screen.getByLabelText('Ключ API')).toHaveAttribute('type','password')
  expect(screen.getByText('Самоулучшение')).toBeInTheDocument()
})
