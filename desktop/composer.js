import { Button, COMPOSER_AREAS, host, useComposerSession, useQuery, useValue } from '@hermes/plugin-sdk';
import { useEffect, useRef, useState } from 'react';
import { jsx, jsxs } from 'react/jsx-runtime';

function current(api, session, owner) {
  const focused = api.state.focusedSessionOwner.get();
  return !!(session.sessionId && session.storedSessionId && owner?.profile && owner.connectionId
    && api.state.focusedSessionId.get() === session.sessionId
    && api.state.focusedStoredSessionId.get() === session.storedSessionId
    && focused?.profile === owner.profile && focused.connectionId === owner.connectionId);
}

export async function dispatchOwned(api, session, owner, arg) {
  if (!current(api, session, owner)) throw new Error('Chat owner unavailable');
  const matches = (await api.profileRoutes()).filter(route => route.connectionId === owner.connectionId
    && route.profile === owner.profile && route.targetProfile);
  if (matches.length !== 1 || !current(api, session, owner)) throw new Error('Chat route changed');
  if (arg === 'watch' && (matches[0].mode !== 'local' || owner.connectionId !== 'local')) throw new Error('Remote viewer unavailable');
  const response = await api.requestProfile(matches[0], 'command.dispatch', {
    session_id: session.sessionId, name: 'realm', arg
  });
  if (!current(api, session, owner) || response?.type !== 'plugin') throw new Error('Chat owner changed');
  const value = JSON.parse(response.output);
  if (!value || typeof value !== 'object' || value.error) throw new Error('Realm request refused');
  return value;
}

export function checkedViewer(raw, id) {
  if (!/^[rv]-[0-9a-f]{24}$/.test(id) || typeof raw !== 'string') throw new Error('Invalid viewer');
  const url = new URL(raw);
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port || url.username || url.password
      || url.search || url.pathname !== `/realms/${id}/view` || !/^#ticket=[A-Za-z0-9_-]{43}$/.test(url.hash)
      || url.href !== raw) throw new Error('Invalid viewer');
  return raw;
}

function Controls({ ctx, session, owner }) {
  const mounted = useRef(false), busy = useRef(false);
  const [pending, setPending] = useState(false), [error, setError] = useState('');
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const result = useQuery({ queryKey: ['realm', owner.connectionId, owner.profile, session.storedSessionId, session.sessionId],
    queryFn: () => dispatchOwned(host, session, owner, 'status --json'), retry: false, refetchInterval: 10000 });
  const data = result.data;
  const live = data?.realms?.find(row => row.kind === data.kind && row.state === 'live');
  async function act(arg) {
    if (busy.current || !mounted.current) return;
    busy.current = true; setPending(true); setError('');
    try {
      const value = await dispatchOwned(host, session, owner, arg);
      if (!mounted.current || !current(host, session, owner)) return;
      if (arg === 'watch') {
        if (!await ctx.os.openExternal(checkedViewer(value.url, live.id))) throw new Error();
      } else await result.refetch();
    } catch { if (mounted.current) setError('Request unavailable. Check /realm status before retrying.'); }
    finally { busy.current = false; if (mounted.current) setPending(false); }
  }
  if (!data || result.isError) return null;
  const button = (label, arg) => jsx(Button, { size: 'micro', variant: 'ghost', disabled: pending,
    onClick: () => void act(arg), children: label }, arg);
  const held = data.permission?.state !== 'optional';
  return jsxs('div', { role: 'group', 'aria-label': 'Private desktop', children: [
    jsx('span', {children: held ? 'Realm: review required · /realm review' : `Realm: ${data.mode} · ${data.kind}${live ? ' · live' : ''}`}),
    !held && button('Use Realm', 'on realm --json'), !held && button('Use Omarchy VM', 'on omarchy --json'),
    live && owner.connectionId === 'local' && button('Watch in browser', 'watch'),
    live && button('Stop', 'stop --json'), !held && data.mode === 'realm' && button('Disable', 'off --json'),
    error && jsx('span', {role: 'alert', children: error})] });
}

export default { id: 'hermes-realms', defaultEnabled: false, name: 'Realms',
  description: 'Controls for the focused conversation’s private desktop.',
  register(ctx) {
    function Composer() {
      const session = useComposerSession(), owner = useValue(host.state.focusedSessionOwner);
      const stored = useValue(host.state.focusedStoredSessionId), live = useValue(host.state.focusedSessionId);
      if (!owner || !live || !stored || session.sessionId !== live || session.storedSessionId !== stored) return null;
      return jsx(Controls, { ctx, session, owner }, JSON.stringify([owner.connectionId, owner.profile, stored, live]));
    }
    ctx.register({ id: 'realm-controls', area: COMPOSER_AREAS.top, render: Composer });
  }
};
