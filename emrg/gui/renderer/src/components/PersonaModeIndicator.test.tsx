import {act, cleanup, fireEvent, render, screen, within} from '@testing-library/react'
import {afterEach, expect, it, vi} from 'vitest'
import {Composer} from './Composer'
import {DaemonBridgeContext, type DaemonBridgeContextValue} from './DaemonBridgeProvider'
import {ForkPanel} from './ForkPanel'
import {PersonaModeIndicator} from './PersonaModeIndicator'
import {createDaemonAppStore} from '../lib/daemonBridge'
import type {Data} from '../lib/forkProtocol'
import {I18nProvider} from '../lib/i18n'
import {createTranscriptStore} from '../lib/transcript'

const active = {
  status: 'ok', active: true, scope: 'project',
  recipient: {provider: 'fixture-provider', model: 'fixture-model', key: 'PRIVATE_FIXTURE'},
}

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  localStorage.clear()
})

it('shows Russian limits and queue caveat, opens Persona, and preserves the composer draft', async () => {
  const request = vi.fn(async (op: string, payload: Data) => {
    if (op === 'badge') return {status: 'ok', generation: 7, count: 0}
    if (op === 'snapshot') return {
      status: 'ok', active: {generation: 7, bundle: 'fixture-commit'}, providers: [], choices: [],
      modules: [], cards: [], jobs: [], errors: [],
    }
    if (op === 'persona' && payload.view === 'composer') return active
    return {status: 'offline'}
  })
  vi.stubGlobal('liflex', {request})
  const sendMessage = vi.fn()
  const {container} = render(<>
    <Composer store={createTranscriptStore()} sid="fixture" busy sendMessage={sendMessage}/>
    <ForkPanel sid="fixture" onChat={vi.fn()}/>
  </>)
  const status = container.querySelector('.persona-mode-indicator [role=status]') as HTMLElement
  await within(status).findByText('Личный режим включён')
  expect(status).toHaveTextContent('Проект · fixture-provider / fixture-model')
  expect(status).toHaveTextContent('Только инструменты «Личности».')
  expect(status).toHaveTextContent('Ваш текст сохраняется')
  expect(status).toHaveTextContent('личный ответ — только в открытом чате')
  expect(status).toHaveTextContent('Для сообщений в очереди режим проверяется заново')
  expect(status).not.toHaveTextContent('PRIVATE_FIXTURE')
  expect(request).toHaveBeenCalledWith('persona', {action: 'status', view: 'composer', sid: 'fixture'})

  const dialog = container.querySelector('dialog')!
  dialog.showModal = () => { dialog.open = true }
  const input = screen.getByTestId('composer-input')
  fireEvent.change(input, {target: {value: 'Синтетический черновик'}})
  fireEvent.click(screen.getByRole('button', {name: 'Открыть настройки личности'}))
  const nav = screen.getByRole('navigation', {name: 'Разделы Liflex'})
  const personaTab = within(nav).getByRole('button', {name: 'Личность'})
  expect(personaTab).toHaveAttribute('aria-pressed', 'true')
  expect(personaTab).toHaveFocus()
  expect(input).toHaveValue('Синтетический черновик')
  expect(sendMessage).not.toHaveBeenCalled()
  await screen.findByText(/Связь прервалась/)
})

it('drops late replies when switching chats and shows offline separately from inactive', async () => {
  let first: (reply: typeof active) => void = () => {}
  const request = vi.fn((_op: string, payload: Data) => payload.sid === 'first'
    ? new Promise(resolve => { first = resolve })
    : Promise.resolve({status: 'ok', active: false}))
  vi.stubGlobal('liflex', {request})
  const store = createDaemonAppStore()
  store.update(state => ({...state, connected: true}))
  const transcript = createTranscriptStore()
  const bridge = {store} as DaemonBridgeContextValue['bridge']
  const tree = (sid: string) => <I18nProvider lang="en">
    <DaemonBridgeContext.Provider value={{bridge, transcript, reinit: () => {}}}>
      <PersonaModeIndicator sid={sid} queued={false}/>
    </DaemonBridgeContext.Provider>
  </I18nProvider>
  const {rerender} = render(tree('first'))
  expect(screen.getByRole('status')).toHaveTextContent('Personal mode unconfirmed')
  rerender(tree('second'))
  await screen.findByText('Personal mode is off for this chat')
  await act(async () => first(active))
  expect(screen.queryByText('fixture-provider / fixture-model')).not.toBeInTheDocument()
  act(() => store.update(state => ({...state, disconnectedBySid: {second: true}})))
  expect(screen.getByRole('status')).toHaveTextContent('Personal mode unconfirmed')
  act(() => store.update(state => ({...state, disconnectedBySid: {}})))
  await screen.findByText('Personal mode is off for this chat')
})

it('expires a confirmed result when refresh hangs and recovers after a route change', async () => {
  vi.useFakeTimers()
  let finish: (reply: typeof active) => void = () => {}
  const request = vi.fn()
    .mockResolvedValueOnce(active)
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    .mockResolvedValue({status: 'ok', active: false})
  vi.stubGlobal('liflex', {request})
  render(<PersonaModeIndicator sid="fixture" queued={false}/>)
  await act(async () => {})
  expect(screen.getByRole('status')).toHaveTextContent('Личный режим включён')
  await act(async () => vi.advanceTimersByTimeAsync(7500))
  expect(screen.getByRole('status')).toHaveTextContent('Личный режим не подтверждён')
  act(() => {window.dispatchEvent(new Event('liflex-models-changed'))})
  await act(async () => finish(active))
  expect(screen.getByRole('status')).toHaveTextContent('Личный режим выключен для этого чата')
})
