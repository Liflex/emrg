import {fireEvent, render, screen, waitFor, within} from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {afterEach, beforeEach, expect, it, vi} from 'vitest'
import {FeatureLog} from './FeatureLog'

const description = {
  ru: {title: 'Поручения', summary: 'Записи сохраняются локально.', verify: 'Откройте очередь.'},
  en: {title: 'Deferred requests', summary: 'Requests are saved locally.', verify: 'Open the queue.'},
  zh: {title: '待处理请求', summary: '请求保存在本地。', verify: '打开队列。'},
}
const catalogItem = {id: 'catalog:requests', status: 'shipped', origin: 'fork', area: 'core',
  revision: '4dbdaa5a', draft_revision: 'a'.repeat(40), shortlisted: false, text: description}
const local = [
  {id: 'card:1', status: 'pending', origin: 'fork', area: 'module', summary: 'В ожидании',
    revision: null, draft_revision: '1', shortlisted: false, initiative: true, redacted: false, history: []},
  {id: 'card:2', status: 'shipped', origin: 'fork', area: 'core', summary: 'Применённая правка',
    revision: 'b'.repeat(40), draft_revision: '2', shortlisted: false, initiative: false, redacted: false,
    history: [{status: 'shipped', at: '2026-12-27 02:10:00'}]},
  {id: 'card:3', status: 'reverted', origin: 'upstream', area: 'core', summary: 'Приватный заголовок',
    revision: 'c'.repeat(40), draft_revision: '3', shortlisted: false, initiative: false, redacted: false,
    history: [{status: 'shipped', at: '2026-12-27 02:11:00'}, {status: 'reverted', at: '2026-12-27 02:12:00'}]},
]
const snapshot = {status: 'ok', catalog_version: 1, catalog: [catalogItem], local}

beforeEach(() => localStorage.setItem('emrg.locale', 'ru'))
afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

it('keeps catalog, pending, applied and reverted separate and filters reverted entries', async () => {
  const send = vi.fn().mockResolvedValue(snapshot)
  const user = userEvent.setup()
  render(<FeatureLog generation={7} active disabled={false} send={send}/>)
  expect(send).not.toHaveBeenCalled()
  await user.tab()
  expect(screen.getByRole('button', {name: 'Журнал функций'})).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(await screen.findByText('Поручения')).toBeInTheDocument()
  expect(screen.getByRole('heading', {name: 'Ожидают применения'})).toBeInTheDocument()
  expect(screen.getByRole('heading', {name: 'Применены'})).toBeInTheDocument()
  expect(screen.getByRole('heading', {name: 'Отменены откатом'})).toBeInTheDocument()
  expect(send.mock.calls).toEqual([['feature_log', {action: 'list', generation: 7}]])

  await user.selectOptions(screen.getByLabelText('Состояние'), 'reverted')
  expect(screen.queryByText('Поручения')).toBeNull()
  expect(screen.queryByText('В ожидании')).toBeNull()
  expect(screen.queryByText('Применённая правка')).toBeNull()
  const reverted = screen.getByRole('article', {name: 'Приватный заголовок'})
  expect(within(reverted).getByText('Оригинал')).toBeInTheDocument()
  await user.click(within(reverted).getByText('История применения'))
  const history = within(reverted).getByRole('list', {name: 'История применения'})
  expect(within(history).getByText(/Применено/)).toBeInTheDocument()
  expect(within(history).getByText(/Отменено откатом/)).toBeInTheDocument()
  await user.selectOptions(screen.getByLabelText('Источник'), 'fork')
  expect(reverted).not.toBeInTheDocument()
})

it('persists shortlist choices independently from explicit sanitized copy', async () => {
  const safe = 'Предложение для EMRG\n\nШаги с вымышленным примером.'
  const user = userEvent.setup()
  const clipboard = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
  let selected = false
  const send = vi.fn(async (_op: string, payload: Record<string, unknown>) => {
    if (payload.action === 'draft') return {status: 'ok', draft: safe, draft_revision: '3'}
    if (payload.action === 'shortlist') selected = payload.selected === true
    return {...snapshot, local: local.map(entry => ({...entry, shortlisted: entry.id === 'card:3' && selected}))}
  })
  render(<FeatureLog generation={7} active disabled={false} send={send}/>)
  const disclosure = screen.getByRole('button', {name: 'Журнал функций'})
  await user.click(disclosure)
  const item = await screen.findByRole('article', {name: 'Приватный заголовок'})
  await user.click(within(item).getByRole('button', {name: 'Отметить для сообщества'}))
  await waitFor(() => expect(within(item).getByRole('button', {name: 'Отметить для сообщества'}))
    .toHaveAttribute('aria-pressed', 'true'))
  await user.click(disclosure)
  await user.click(disclosure)
  const shortlisted = await screen.findByRole('article', {name: 'Приватный заголовок'})
  expect(within(shortlisted).getByRole('button', {name: 'Отметить для сообщества'}))
    .toHaveAttribute('aria-pressed', 'true')
  await user.click(screen.getByLabelText('Только список для сообщества'))
  expect(screen.queryByText('Применённая правка')).toBeNull()
  await user.click(within(shortlisted).getByRole('button', {name: 'Черновик для сообщества'}))
  const preview = await screen.findByRole('textbox', {name: 'Предпросмотр черновика'})
  expect(preview).toHaveValue(safe)
  expect(preview).toHaveFocus()
  expect(clipboard).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', {name: 'Скопировать черновик'}))
  expect(clipboard).toHaveBeenCalledExactlyOnceWith(safe)
  expect(send.mock.calls.filter(([, payload]) => payload.action !== 'list')).toEqual([
    ['feature_log', {action: 'shortlist', id: 'card:3', selected: true, generation: 7}],
    ['feature_log', {action: 'draft', id: 'card:3', lang: 'ru', generation: 7, expected_revision: '3'}],
  ])
})

it('drops responses and clipboard previews when the window generation changes', async () => {
  let finish: (reply: {status: string; draft: string; draft_revision: string}) => void = () => {}
  const send = vi.fn((_op, payload) => payload.action === 'draft'
    ? new Promise(resolve => {finish = resolve})
    : Promise.resolve(snapshot))
  const view = render(<FeatureLog generation={7} active disabled={false} send={send}/>)
  fireEvent.click(screen.getByRole('button', {name: 'Журнал функций'}))
  const item = await screen.findByRole('article', {name: 'Поручения'})
  fireEvent.click(within(item).getByRole('button', {name: 'Черновик для сообщества'}))
  view.rerender(<FeatureLog generation={8} active disabled={false} send={send}/>)
  await screen.findByRole('article', {name: 'Поручения'})
  finish({status: 'ok', draft: 'stale text', draft_revision: catalogItem.draft_revision})
  expect(screen.queryByRole('button', {name: 'Скопировать черновик'})).toBeNull()
  expect(send.mock.calls.at(-1)).toEqual(['feature_log', {action: 'list', generation: 8}])
})

it.each([
  [{status: 'stale'}, 'Запись изменилась. Обновите журнал и выберите её снова.'],
  [{status: 'ok', draft: 'Different text', draft_revision: 'd'.repeat(40)},
    'Журнал временно недоступен. Обновите его, чтобы проверить текущее состояние.'],
])('keeps an unpinned draft off the clipboard and requires refresh', async (reply, notice) => {
  const clipboard = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
  const send = vi.fn(async (_op: string, payload: Record<string, unknown>) =>
    payload.action === 'draft' ? reply : snapshot)
  render(<FeatureLog generation={7} active disabled={false} send={send}/>)
  fireEvent.click(screen.getByRole('button', {name: 'Журнал функций'}))
  const item = await screen.findByRole('article', {name: 'Поручения'})
  fireEvent.click(within(item).getByRole('button', {name: 'Черновик для сообщества'}))
  expect(await screen.findByRole('alert')).toHaveTextContent(notice)
  expect(screen.queryByRole('button', {name: 'Скопировать черновик'})).toBeNull()
  expect(clipboard).not.toHaveBeenCalled()
  expect(send).toHaveBeenLastCalledWith('feature_log', {
    action: 'draft', id: catalogItem.id, lang: 'ru', generation: 7, expected_revision: catalogItem.draft_revision,
  })
  fireEvent.click(screen.getByRole('button', {name: 'Обновить журнал'}))
  expect(await screen.findByRole('article', {name: 'Поручения'})).toBeInTheDocument()
})

it.each([['en', 'Feature journal', 'Deferred requests'], ['zh', '功能日志', '待处理请求']])(
  'renders the current catalog in %s', async (locale, title, feature) => {
    localStorage.setItem('emrg.locale', locale)
    render(<FeatureLog generation={7} active disabled={false} send={vi.fn().mockResolvedValue(snapshot)}/>)
    fireEvent.click(screen.getByRole('button', {name: title}))
    expect(await screen.findByRole('article', {name: feature})).toBeInTheDocument()
  },
)
