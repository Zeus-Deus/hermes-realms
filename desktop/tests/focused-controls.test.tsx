import { host } from '@hermes/plugin-sdk'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ComposerTopSlot } from '@/app/chat/composer/composer-top-slot'
import { createPluginContext } from '@/contrib/plugin'
import { registry } from '@/contrib/registry'
import { SETTINGS_PLUGINS_AREA } from '@/contrib/settings-pages'
import { $activeSessionId, $selectedStoredSessionId, $sessions } from '@/store/session'
import plugin from '../plugin.js'

// Exercise the delivered module, real host contribution registry, composer session
// context, focused owner atoms and query cache. Only RPC and OS launch are doubles.
const dispose: Array<() => void> = []
const clients: QueryClient[] = []
const id = `r-${'a'.repeat(24)}`
const route = { profile: 'work', targetProfile: 'work', mode: 'local' as const, connectionId: 'local' }
const status = { permission: { state: 'optional' }, requested: true, mode: 'realm', kind: 'realm',
  setup: { ready: true }, realms: [{ kind: 'realm', state: 'live', id }] }
const ticket = `http://127.0.0.1:39516/realms/${id}/view#ticket=${'x'.repeat(43)}`
const envelope = (data: unknown) => ({ type: 'plugin', output: JSON.stringify(data) })
const focus = (id: string | null) => { $activeSessionId.set(id); $selectedStoredSessionId.set(id) }
function mount(reply: (arg: string, session: string) => unknown = () => status, connection = 'local', mode = connection === 'local' ? 'local' : 'remote', renderer = 'file:///app/index.html') {
  vi.spyOn(document, 'URL', 'get').mockReturnValue(renderer)
  $sessions.set(['first', 'second'].map(id => ({ id, profile: 'work', connection_id: connection })) as never)
  focus('first')
  vi.spyOn(host, 'profileRoutes').mockResolvedValue([{ ...route, connectionId: connection, mode: mode as 'local' | 'remote' }])
  const rpc = vi.spyOn(host, 'requestProfile').mockImplementation(async (_r, _m, p) => envelope(await reply(String(p?.arg), String(p?.session_id))))
  const ctx = createPluginContext('hermes-realms', fn => dispose.push(fn))
  const open = vi.spyOn(ctx.os, 'openExternal').mockResolvedValue(true)
  plugin.register(ctx)
  const client = new QueryClient({defaultOptions: {queries: { retry: false }}})
  clients.push(client)
  const view = render(<QueryClientProvider client={client}>
    <section aria-label="First"><ComposerTopSlot sessionId="first"/></section>
    <section aria-label="Second"><ComposerTopSlot sessionId="second"/></section>
    <section aria-label="Draft"><ComposerTopSlot/></section>
  </QueryClientProvider>)
  return { view, rpc, open, client }
}
afterEach(() => {
  cleanup(); dispose.splice(0).forEach(fn => fn()); clients.splice(0).forEach(client => client.clear())
  vi.restoreAllMocks(); focus(null); $sessions.set([])
})

it('renders controls only in the focused bound composer and changes owner without a stale frame', async () => {
  const {view, rpc} = mount()
  const first = within(view.getByRole('region', { name: 'First' })), second = within(view.getByRole('region', {name:'Second'}))
  await first.findByRole('group', {name:'Private desktop'})
  expect(second.queryByRole('group')).toBeNull()
  expect(rpc.mock.calls.map(call => call[2]?.session_id)).toEqual(['first'])
  act(() => focus('second'))
  expect(first.queryByRole('group')).toBeNull()
  await second.findByRole('group', {name:'Private desktop'})
  expect(rpc.mock.calls.at(-1)?.[2]?.session_id).toBe('second')
  act(() => $sessions.set([{ id: 'second', profile:'work', connection_id:'local' }, { id: 'second', profile:'work', connection_id:'other' }] as never))
  expect(view.queryByRole('group')).toBeNull()
})

it('opens the selected live viewer only on an explicit click and never caches or displays its ticket', async () => {
  const { view, open, client } = mount(arg => arg === 'watch' ? {url:ticket} : status)
  const watch = await view.findByRole('button', {name:'Watch in browser'})
  expect(view.queryByRole('button', {name:'Use Realm'})).toBeNull()
  expect(view.queryByRole('button', {name:'Use Omarchy VM'})).toBeNull()
  expect(open).not.toHaveBeenCalled(); fireEvent.click(watch)
  await waitFor(() => expect(open).toHaveBeenCalledWith(ticket))
  expect(JSON.stringify(client.getQueryCache().getAll().map(q=>q.state))).not.toContain('#ticket')
  expect(view.container.innerHTML).not.toContain('#ticket')
})

it('drops a late Watch result after focus moves', async () => {
  let finish!: (value: unknown) => void
  const pending = new Promise(resolve => { finish=resolve })
  const {view, rpc, open} = mount(arg => arg === 'watch' ? pending : status)
  fireEvent.click(await view.findByRole('button', {name:'Watch in browser'}))
  await waitFor(() => expect(rpc.mock.calls.some(c => c[2]?.arg === 'watch')).toBe(true))
  act(() => focus('second'))
  await act(async () => { finish({url:ticket}); await pending })
  expect(open).not.toHaveBeenCalled(); expect(view.queryByRole('alert')).toBeNull()
})

it('does not open a loopback ticket if the route changed during Watch', async () => {
  const {view, open} = mount(arg => {
    if (arg !== 'watch') return status
    vi.mocked(host.profileRoutes).mockResolvedValue([{...route, mode: 'remote'}])
    return {url: ticket}
  })
  fireEvent.click(await view.findByRole('button', {name:'Watch in browser'}))
  await view.findByRole('alert'); expect(open).not.toHaveBeenCalled()
})

it('never mutates a route retargeted since the displayed status', async () => {
  const { view, rpc } = mount()
  const disable = await view.findByRole('button', {name:'Disable'})
  vi.mocked(host.profileRoutes).mockResolvedValue([{...route, targetProfile:'other'}])
  fireEvent.click(disable)
  await view.findByRole('alert')
  expect(rpc.mock.calls.map(c=>c[2]?.arg)).toEqual(['status --json'])
})

it('does not dispatch an action after its contribution unloads during route discovery', async () => {
  const {view, rpc} = mount()
  const disable = await view.findByRole('button', {name:'Disable'})
  let finish!: (routes: typeof route[]) => void
  const pending = new Promise<typeof route[]>(resolve => { finish=resolve })
  vi.mocked(host.profileRoutes).mockReturnValueOnce(pending)
  fireEvent.click(disable); view.unmount()
  await act(async () => { finish([route]); await pending })
  expect(rpc.mock.calls.map(c=>c[2]?.arg)).toEqual(['status --json'])
})

it('does not treat a Webapp server’s local registry as the user’s local machine', async () => {
  const {view, rpc} = mount(() => status, 'local', 'local', 'https://hermes.example.test/app')
  await view.findByRole('group', {name:'Private desktop'})
  expect(view.queryByRole('button', {name:'Watch in browser'})).toBeNull()
  expect(rpc.mock.calls.map(c=>c[2]?.arg)).toEqual(['status --json'])
})

it('supports a local Desktop route with an opaque connection ID', async () => {
  const {view, open} = mount(arg => arg === 'watch' ? {url:ticket} : status, 'opaque-id', 'local')
  fireEvent.click(await view.findByRole('button', {name:'Watch in browser'}))
  await waitFor(() => expect(open).toHaveBeenCalledWith(ticket))
})

it('offers no browser action for remote loopback', async () => {
  const {view, rpc, open} = mount(() => status, 'remote')
  await view.findByRole('group', {name:'Private desktop'})
  expect(view.queryByRole('button',{name:'Watch in browser'})).toBeNull()
  expect(rpc.mock.calls.map(c=>c[2]?.arg)).toEqual(['status --json']); expect(open).not.toHaveBeenCalled()
})

it('does not expose a raw invalid ticket or open a replaced target', async () => {
  const {view, open} = mount(arg => arg === 'watch' ? {url:ticket.replace(id,`v-${'b'.repeat(24)}`)} : status)
  fireEvent.click(await view.findByRole('button', {name:'Watch in browser'}))
  await view.findByRole('alert'); expect(view.container.innerHTML).not.toContain('#ticket'); expect(open).not.toHaveBeenCalled()
})

it.each([
  ['Use Realm', 'on realm --json'], ['Use Omarchy VM', 'on omarchy --json'],
  ['Disable', 'off --json'], ['Stop', 'stop --json']
])('routes %s to the displayed conversation and rereads its status', async (label, arg) => {
  const {view, rpc} = mount(() => label.startsWith('Use') ? {...status, realms: []} : status)
  fireEvent.click(await view.findByRole('button', {name: label}))
  await waitFor(() => expect(rpc.mock.calls.map(c => c[2]?.arg)).toEqual(['status --json', arg, 'status --json']))
  expect(rpc).toHaveBeenCalledWith(route, 'command.dispatch', {session_id:'first', name:'realm', arg})
})

it('does not offer to stop an earlier desktop before its permission review', async () => {
  const {view} = mount(() => ({...status, permission:{state:'legacy-pending'}}))
  await view.findByText(/\/realm review/)
  expect(view.queryByRole('button',{name:'Stop'})).toBeNull()
  expect(view.queryByRole('button',{name:'Use Realm'})).toBeNull()
})

it('describes setup for the requested kind even if the previous kind is still selected', async () => {
  const {view,rpc} = mount(() => ({...status, requested_kind:'omarchy-vm', vm_setup:{ready:false}, realms:[]}))
  await view.findByText(/hermes realms vm doctor/)
  expect(rpc.mock.calls.map(c=>c[2]?.arg)).toEqual(['status --json'])
})

it('shows missing prerequisites for either kind before selection and starts only the chosen setup', async () => {
  const {view,rpc} = mount(arg => arg === 'setup vm' ? {state:'running'} : {...status, requested:false, realms:[],
    vm_setup:{ready:false, package_command:'pacman -S --needed qemu-full'}})
  const setup = await view.findByRole('button',{name:'Set up Omarchy VM'})
  expect(view.getByText('pacman -S --needed qemu-full')).toBeTruthy()
  expect(view.getByRole('button',{name:/Copy package command/})).toBeTruthy()
  expect(rpc.mock.calls.map(c=>c[2]?.arg)).toEqual(['status --json'])
  fireEvent.click(setup)
  await waitFor(()=>expect(rpc.mock.calls.map(c=>c[2]?.arg)).toEqual(['status --json','setup vm','status --json']))
})

it('distinguishes a failed VM request from an actual selection', async () => {
  const {view} = mount(() => ({...status, selected_kind:null, failed_requested_kind:'omarchy-vm', realms:[]}))
  await view.findByText(/Omarchy VM request failed/)
  expect(view.queryByText(/selected · starts/)).toBeNull()
})

it('publishes manual profile management in the official Settings slot without ambient requests', () => {
  const ctx = createPluginContext('hermes-realms', fn => dispose.push(fn))
  const rest = vi.spyOn(ctx,'rest'); const rpc = vi.spyOn(host,'requestProfile')
  plugin.register(ctx)
  const page = registry.getArea(SETTINGS_PLUGINS_AREA).find(c=>c.source === 'plugin:hermes-realms')
  expect(page).toBeDefined()
  const Settings = page!.render!
  const view = render(<Settings/>)
  expect(view.getByText(/hermes realms vm settings/)).toBeTruthy()
  expect(rest).not.toHaveBeenCalled(); expect(rpc).not.toHaveBeenCalled()
})
