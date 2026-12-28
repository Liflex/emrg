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
  expect(within(rows[0]).getByRole('button',{name:'Тестовый сеанс · s-current'})).toBeEnabled()
  expect(within(rows[1]).getByText('Сеанс без названия')).toBeVisible()
  expect(within(rows[1]).getAllByLabelText('Нет замера')).toHaveLength(3)
  expect(within(rows[1]).queryByRole('button')).toBeNull()
  expect(screen.getByText('Ответ в чате')).toBeVisible()
  expect(screen.getByText('Другая задача')).toBeVisible()
  expect(screen.queryByText('synthetic-unexpected-kind')).toBeNull()
  expect(screen.getByText(/Токены из кэша уже входят во ввод/)).toBeVisible()
  expect(screen.getByRole('region',{name:'Расход по сеансам'})).toHaveAttribute('tabindex','0')
})

it('shows unmeasured usage immediately after switching to a session absent from the reading', () => {
  const statistics = {...source, nameOf: (id: string) => id === 's-next' ? 'Новый сеанс' : source.nameOf(id)}
  const view = (sid: string) => <OwnerStatistics source={statistics} sid={sid} jobs={[]}
    blocked={false} controllerUnavailable={false} onOpened={vi.fn()}/>
  const {rerender} = render(view('s-current'))
  const current = within(screen.getByRole('article',{name:'Текущий сеанс'}))
  expect(current.getByText('Тестовый сеанс')).toBeVisible()
  expect(current.getAllByRole('definition').map(cell => cell.textContent)).toEqual(['30','11','0'])

  rerender(view('s-next'))
  expect(current.getByText('Новый сеанс')).toBeVisible()
  expect(current.getAllByRole('definition').map(cell => cell.textContent)).toEqual(['—','—','—'])
  expect(current.getAllByLabelText('Нет замера')).toHaveLength(3)
  const machine = within(screen.getByRole('article',{name:'На этой машине'}))
  expect(machine.getAllByRole('definition').map(cell => cell.textContent)).toEqual(['90','31','13'])
})

it('shows cached data offline, disables jumps during drain, and surfaces resume failures', async () => {
  const openSession = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true)
  const onOpened = vi.fn()
  const view = (connected: boolean, blocked: boolean, controllerUnavailable=false) =>
    <OwnerStatistics source={{...source,connected,openSession}} sid={null} jobs={[]}
      blocked={blocked} controllerUnavailable={controllerUnavailable} onOpened={onOpened}/>
  const {rerender} = render(view(false,true,true))
  const jump = screen.getByRole('button',{name:'Тестовый сеанс · s-current'})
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

it('distinguishes unnamed sessions and omits the empty unassigned placeholder', () => {
  const reading = {
    input:23,cache:0,output:0,
    windowStart:null,windowEnd:null,
    groups: [
      {session:'s-fixture-00000001',input:12,cache:0,output:0,calls:1},
      {session:'s-fixture-00000002',input:8,cache:0,output:0,calls:1},
      {session:'sub-fixture',input:3,cache:0,output:0,calls:1},
      {session:null,input:null,cache:0,output:null,calls:0},
    ],
  }
  render(<OwnerStatistics source={{...source,reading,nameOf:()=>undefined,canOpen:()=>true}}
    sid="s-fixture-00000001" jobs={[]} blocked={false} controllerUnavailable={false} onOpened={vi.fn()}/>)
  const current = within(screen.getByRole('article',{name:'Текущий сеанс'}))
  expect(current.getByText('s-fixture-00000001')).toBeVisible()
  const table = within(screen.getByRole('table'))
  const first = table.getByRole('button',{name:'Сеанс без названия · s-fixture-00000001'})
  expect(first).toHaveTextContent('Сеанс без названия · 00000001')
  expect(first.closest('th')).toHaveAttribute('aria-current','true')
  expect(table.getByRole('button',{name:'Сеанс без названия · s-fixture-00000002'})).toBeEnabled()
  expect(within(table.getByText('sub-fixture').closest('th')!).queryByRole('button')).toBeNull()
  expect(table.getAllByRole('button')).toHaveLength(2)
  expect(screen.queryByRole('article',{name:'Расход без привязки к сеансу'})).toBeNull()
})
