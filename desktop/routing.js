// A composer has session IDs but no connection. Only the focused, uniquely
// resolved owner can supply the missing half. Never use ambient plugin REST.
export function current(api, session, owner) {
  const focused = api.state.focusedSessionOwner.get();
  return !!(session.sessionId && session.storedSessionId && owner?.profile && owner.connectionId
    && api.state.focusedSessionId.get() === session.sessionId
    && api.state.focusedStoredSessionId.get() === session.storedSessionId
    && focused?.profile === owner.profile && focused.connectionId === owner.connectionId);
}

export async function ownedRoute(api, session, owner, expected) {
  if (!current(api, session, owner)) throw new Error('Chat owner unavailable');
  const matches = (await api.profileRoutes()).filter(route => route.connectionId === owner.connectionId
    && route.profile === owner.profile);
  const route = matches[0];
  if (!current(api, session, owner) || matches.length !== 1 || !route.targetProfile?.trim()
      || !['local', 'remote'].includes(route.mode)
      || (expected && (route.targetProfile !== expected.targetProfile || route.mode !== expected.mode))) {
    throw new Error('Chat route changed');
  }
  return route;
}

// On the browser Webapp, even a remote server advertises its own registry
// as mode: 'local'. Only the installed file-backed Desktop renderer can
// safely interpret that route's loopback viewer address on this machine.
export const localViewer = route => route.mode === 'local' && document.URL.startsWith('file:///');

async function request(api, session, owner, arg, { expected, active = () => true } = {}) {
  const route = await ownedRoute(api, session, owner, expected);
  const allowed = () => active() && current(api, session, owner);
  if (!allowed()) throw new Error('Chat owner changed');
  if (arg === 'watch' && !localViewer(route)) throw new Error('Remote viewer unavailable');
  const response = await api.requestProfile(route, 'command.dispatch', {
    session_id: session.sessionId, name: 'realm', arg
  });
  if (!allowed() || response?.type !== 'plugin') throw new Error('Chat owner changed');
  const value = JSON.parse(response.output);
  if (!value || typeof value !== 'object' || Array.isArray(value) || value.error) throw new Error('Realm request refused');
  return { value, route };
}

export function readStatus(api, session, owner, signal) {
  return request(api, session, owner, 'status --json', { active: () => !signal.aborted });
}

export async function dispatchOwned(api, session, owner, arg, options) {
  return (await request(api, session, owner, arg, options)).value;
}

export function checkedViewer(raw, id) {
  if (!/^[rv]-[0-9a-f]{24}$/.test(id) || typeof raw !== 'string') throw new Error('Invalid viewer');
  const url = new URL(raw);
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port || url.username || url.password
      || url.search || url.pathname !== `/realms/${id}/view` || !/^#ticket=[A-Za-z0-9_-]{43}$/.test(url.hash)
      || url.href !== raw) throw new Error('Invalid viewer');
  return raw;
}
