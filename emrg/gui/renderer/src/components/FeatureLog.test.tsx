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
const range = {start: 'd'.repeat(40), tip: 'e'.repeat(40), at: '2026-12-27 02:11:12'}
const decisions = ['reject', 'cancel', 'skip_history']
const skipped = decisions.map(decision => ({
  ...local[2], id: `upstream-skip:${decision}`, status: 'skipped', summary: null, revision: null,
  draft_revision: undefined, history: [], upstream: {...range, decision, active: false},
}))
const activeUpstream = {
  ...local[2], id: 'card:4', status: 'shipped', summary: null, revision: 'c'.repeat(40),
  upstream: {...range, decision: 'applied', active: true},
  history: [{status: 'shipped', at: range.at},
    {status: 'reverted', at: '2026-12-27 02:12:34', target_revision: 'f'.repeat(40)}],
}

beforeEach(() => localStorage.setItem('emrg.locale', 'ru'))
afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

it('keeps catalog, pending, applied and reverted separate and filters reverted entries', async () => {
  const send = vi.fn().mockResolvedValue(snapshot)
  const user = userEvent.setup()
  const view = render(<FeatureLog generation={7} active={false} disabled={false} send={send}/>)
  expect(send).not.toHaveBeenCalled()
  view.rerender(<FeatureLog generation={7} active disabled={false} send={send}/>)
  expect(screen.getByRole('heading', {name: 'Журнал функций'})).toBeVisible()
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

it.each([
  {
    locale: 'ru', journal: 'Журнал функций', status: 'Состояние', title: 'Обновление оригинала',
    skippedGroup: 'Пропущенные обновления оригинала', shippedGroup: 'Применены',
    outcomes: ['Отклонено', 'Отменено', 'Переписанная история пропущена'], applied: 'Применено',
    rangeLabel: 'Диапазон оригинала', decision: 'Решение', merge: 'Локальный коммит интеграции',
    active: 'Запущенная версия', history: 'История применения', rollback: 'Отменено откатом',
    restored: 'Восстановленный коммит', shortlist: 'Только список для сообщества',
  },
  {
    locale: 'en', journal: 'Feature journal', status: 'Status', title: 'Upstream update',
    skippedGroup: 'Skipped upstream updates', shippedGroup: 'Applied changes',
    outcomes: ['Rejected', 'Cancelled', 'Rewritten history skipped'], applied: 'Applied',
    rangeLabel: 'Upstream range', decision: 'Decision', merge: 'Local merge commit',
    active: 'Running version', history: 'Application history', rollback: 'Reverted',
    restored: 'Restored commit', shortlist: 'Community shortlist only',
  },
  {
    locale: 'zh', journal: '功能日志', status: '状态', title: '上游更新',
    skippedGroup: '已跳过的上游更新', shippedGroup: '已应用的变更',
    outcomes: ['已拒绝', '已取消', '已跳过改写的历史'], applied: '已应用',
    rangeLabel: '上游提交范围', decision: '决定', merge: '本地合入提交',
    active: '正在运行的版本', history: '应用历史', rollback: '已回退',
    restored: '恢复的提交', shortlist: '仅显示社区提案候选清单',
  },
])('renders and filters each upstream outcome in $locale', async labels => {
  localStorage.setItem('emrg.locale', labels.locale)
  const user = userEvent.setup()
  const send = vi.fn().mockResolvedValue({...snapshot, local: [...local, activeUpstream, ...skipped]})
  const view = render(<FeatureLog generation={7} active disabled={false} send={send}/>)
  expect(screen.getByRole('heading', {name: labels.journal})).toBeVisible()
  await screen.findByRole('heading', {name: labels.skippedGroup})
  const filter = screen.getByLabelText(labels.status)
  await user.selectOptions(filter, 'skipped')
  expect(screen.queryByRole('heading', {name: labels.shippedGroup})).not.toBeInTheDocument()
  const entries = screen.getAllByRole('article', {name: labels.title})
  expect(entries).toHaveLength(3)
  entries.forEach((entry, index) => {
    const item = within(entry)
    expect(item.getByText(labels.rangeLabel)).toBeInTheDocument()
    expect(item.getByText(range.start)).toBeInTheDocument()
    expect(item.getByText(range.tip)).toBeInTheDocument()
    expect(item.getByText(labels.decision)).toBeInTheDocument()
    expect(item.getByText(labels.outcomes[index], {exact: false})).toBeInTheDocument()
    expect(entry.querySelector('time')).toHaveAttribute('datetime', '2026-12-27T02:11:12Z')
    expect(item.queryByText(labels.merge)).not.toBeInTheDocument()
    expect(item.queryByRole('button')).not.toBeInTheDocument()
  })
  await user.click(screen.getByLabelText(labels.shortlist))
  expect(screen.queryByRole('article', {name: labels.title})).not.toBeInTheDocument()
  view.rerender(<FeatureLog generation={7} active={false} disabled={false} send={send}/>)
  view.rerender(<FeatureLog generation={7} active disabled={false} send={send}/>)
  expect(screen.getByLabelText(labels.shortlist)).toBeChecked()
  await user.click(screen.getByLabelText(labels.shortlist))
  await user.selectOptions(screen.getByLabelText(labels.status), 'shipped')
  expect(screen.queryByRole('heading', {name: labels.skippedGroup})).not.toBeInTheDocument()
  const applied = within(screen.getByRole('article', {name: labels.title}))
  expect(applied.getByText(labels.applied, {exact: false, selector: 'dd'})).toBeInTheDocument()
  expect(applied.getByText(labels.active)).toBeInTheDocument()
  expect(applied.getByText(labels.merge)).toBeInTheDocument()
  expect(applied.getByText(activeUpstream.revision)).toBeInTheDocument()
  await user.click(applied.getByText(labels.history))
  const history = within(applied.getByRole('list', {name: labels.history}))
  expect(history.getByText(labels.rollback, {exact: false})).toBeInTheDocument()
  expect(history.getByText(labels.restored, {exact: false})).toBeInTheDocument()
  expect(history.getByText('f'.repeat(40))).toBeInTheDocument()
  expect(send.mock.calls).toEqual([
    ['feature_log', {action: 'list', generation: 7}],
  ])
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
  const view = render(<FeatureLog generation={7} active disabled={false} send={send}/>)
  const item = await screen.findByRole('article', {name: 'Приватный заголовок'})
  await user.click(within(item).getByRole('button', {name: 'Отметить для сообщества'}))
  await waitFor(() => expect(within(item).getByRole('button', {name: 'Отметить для сообщества'}))
    .toHaveAttribute('aria-pressed', 'true'))
  view.rerender(<FeatureLog generation={7} active={false} disabled={false} send={send}/>)
  view.rerender(<FeatureLog generation={7} active disabled={false} send={send}/>)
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
  view.rerender(<FeatureLog generation={7} active disabled send={send}/>)
  expect(screen.queryByRole('textbox', {name: 'Предпросмотр черновика'})).toBeNull()
  view.rerender(<FeatureLog generation={7} active disabled={false} send={send}/>)
  expect(screen.getByRole('textbox', {name: 'Предпросмотр черновика'})).toHaveValue(safe)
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
    expect(screen.getByRole('heading', {name: title})).toBeVisible()
    expect(await screen.findByRole('article', {name: feature})).toBeInTheDocument()
  },
)
