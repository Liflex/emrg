import {fireEvent, render, screen, within} from '@testing-library/react'
import {afterEach, beforeEach, expect, it, vi} from 'vitest'
import {OwnerStatistics, type StatisticsSource} from './OwnerStatistics'

const source: StatisticsSource = {
  connected: true,
  nameOf: id => id === 's-current' ? 'Тестовый сеанс' : undefined,
  canOpen: id => id === 's-current',
  openSession: async () => true,
  reading: {
    input: 90, cache: 31, output: 13,
    sessionInput: 30, sessionCache: 11, sessionOutput: 0,
    windowStart: 1_798_400_000, windowEnd: 1_798_486_400,
    groups: [
      {session: 's-current', input: 30, cache: 11, output: 0, calls: 1},
      {session: 's-orphan', input: null, cache: null, output: null, calls: 1},
      {session: null, input: 60, cache: 20, output: 13, calls: 2},
    ],
  },
}

beforeEach(() => localStorage.setItem('emrg.locale','ru'))
afterEach(() => localStorage.clear())

it('keeps machine, current session, zero, null and unassigned usage distinct', () => {
  render(<OwnerStatistics source={source} sid="s-current" jobs={['chat','synthetic-unexpected-kind']}
    blocked={false} controllerUnavailable={false} onOpened={vi.fn()}/>)
  const numbers = (name: string) => within(screen.getByRole('article',{name}))
    .getAllByRole('definition').map(cell => cell.textContent)
  expect(numbers('На этой машине')).toEqual(['90','31','13'])
  expect(numbers('Текущий сеанс')).toEqual(['30','11','0'])
  expect(numbers('Расход без привязки к сеансу')).toEqual(['60','20','13'])
  const rows = within(screen.getByRole('table')).getAllByRole('row').slice(1)
  expect(within(rows[0]).getByRole('button',{name:'Тестовый сеанс'})).toBeEnabled()
  expect(within(rows[1]).getByText('Сеанс без названия')).toBeVisible()
  expect(within(rows[1]).getAllByLabelText('Нет замера')).toHaveLength(3)
  expect(within(rows[1]).queryByRole('button')).toBeNull()
  expect(screen.getByText('Ответ в чате')).toBeVisible()
  expect(screen.getByText('Другая задача')).toBeVisible()
  expect(screen.queryByText('synthetic-unexpected-kind')).toBeNull()
  expect(screen.getByText(/Токены из кэша уже входят во ввод/)).toBeVisible()
  expect(screen.getByRole('region',{name:'Расход по сеансам'})).toHaveAttribute('tabindex','0')
})

it('shows cached data offline, disables jumps during drain, and surfaces resume failures', async () => {
  const openSession = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true)
  const onOpened = vi.fn()
  const view = (connected: boolean, blocked: boolean, controllerUnavailable=false) =>
    <OwnerStatistics source={{...source,connected,openSession}} sid={null} jobs={[]}
      blocked={blocked} controllerUnavailable={controllerUnavailable} onOpened={onOpened}/>
  const {rerender} = render(view(false,true,true))
  const jump = screen.getByRole('button',{name:'Тестовый сеанс'})
  expect(screen.getByText(/Показаны последние полученные данные/)).toBeVisible()
  expect(screen.getByText('Состояние задач пока недоступно.')).toBeVisible()
  expect(screen.getByText('Откройте сеанс, чтобы увидеть его показатели.')).toBeVisible()
  expect(jump).toBeDisabled()
  rerender(view(true,true))
  expect(jump).toBeDisabled()
  expect(screen.getByText('Сейчас активных задач нет.')).toBeVisible()
  rerender(view(true,false))
  fireEvent.click(jump)
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось открыть сеанс.')
  expect(onOpened).not.toHaveBeenCalled()
  fireEvent.click(jump)
  await vi.waitFor(() => expect(onOpened).toHaveBeenCalledOnce())
  expect(openSession.mock.calls).toEqual([['s-current'],['s-current']])
})
