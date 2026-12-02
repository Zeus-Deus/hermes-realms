import { describe, expect, it, vi } from 'vitest'
import { COMPOSER_AREAS } from '@hermes/plugin-sdk'
import plugin, { checkedViewer, dispatchOwned } from '../plugin.js'

const session = { sessionId: 'live-id', storedSessionId: 'stored' }
const owner = { profile: 'work', connectionId: 'local' }
const route = { ...owner, mode: 'local', targetProfile: 'work' }
const sdk = () => ({
  state: { focusedSessionId: { get: () => 'live-id' }, focusedSessionOwner: { get: () => owner }, focusedStoredSessionId: { get: () => 'stored' } },
  profileRoutes: vi.fn(async () => [route]),
  requestProfile: vi.fn(async () => ({ type: 'plugin', output: '{"kind":"realm"}' }))
})

describe('official composer', () => {
  it('registers a render contribution on the published slot', () => {
    const register = vi.fn()
    plugin.register({ register, registerSettingsPage: vi.fn() })
    expect(register).toHaveBeenCalledWith(expect.objectContaining({ area: COMPOSER_AREAS.top, render: expect.any(Function) }))
  })
  it('addresses the exact connection, profile and runtime chat', async () => {
    const host = sdk()
    expect(await dispatchOwned(host, session, owner, 'status --json')).toEqual({kind: 'realm'})
    expect(host.requestProfile).toHaveBeenCalledWith(route, 'command.dispatch', { profile: 'work', session_id: 'live-id', name: 'realm', arg: 'status --json' })
  })
  it('does not dispatch when focus changes during route discovery', async () => {
    const host = sdk()
    host.profileRoutes.mockImplementation(async () => { host.state.focusedStoredSessionId.get = () => 'other'; return [route] })
    await expect(dispatchOwned(host, session, owner, 'stop --json')).rejects.toThrow()
    expect(host.requestProfile).not.toHaveBeenCalled()
  })
  it('opens only a literal loopback ticket for the selected live realm', () => {
    const id = 'r-' + 'a'.repeat(24)
    const url = `http://127.0.0.1:34567/realms/${id}/view#ticket=${'a'.repeat(43)}`
    expect(checkedViewer(url, id)).toBe(url)
    for (const value of [url.replace('127.0.0.1', 'example.org'), url.replace('/view', '/elsewhere'), url.replace(id, 'other'), url + '&other=x']) {
      expect(() => checkedViewer(value, id)).toThrow()
    }
  })
})
