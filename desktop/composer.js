import { Button, COMPOSER_AREAS, host, useComposerSession, useQuery, useValue } from '@hermes/plugin-sdk';
import { useEffect, useRef, useState } from 'react';
import { jsx, jsxs } from 'react/jsx-runtime';
import { checkedViewer, current, dispatchOwned, localViewer, ownedRoute, readStatus } from './routing.js';
import { ProfileHelp } from './profile-help.js';

function summary(data, row) {
  const name = data.kind === 'omarchy-vm' ? 'Omarchy VM' : 'Realm';
  if (data.mode === 'host') return row?.state === 'live' ? `${name} disabled · still running` : 'Private desktop disabled';
  const failed = data.failed_requested_kind === 'omarchy-vm' ? 'Omarchy VM' : 'Realm';
  if (data.failed_requested_kind) return `${failed} request failed · ${row ? `${name} ${row.state}` : data.selected_kind ? `${name} selected` : 'none selected'}`;
  if (!row) return data.selected_kind ? `${name} selected · starts when needed` : 'Private desktop available · none selected';
  return `${name} · ${row.state}${row.controlled ? ' · you have control' : ''}`;
}

function Controls({ ctx, session, owner }) {
  const mounted = useRef(false), busy = useRef(false);
  const [pending, setPending] = useState(false), [error, setError] = useState('');
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const result = useQuery({
    queryKey: ['hermes-realms', owner.connectionId, owner.profile, session.storedSessionId, session.sessionId],
    queryFn: ({ signal }) => readStatus(host, session, owner, signal), retry: false, refetchInterval: 5000
  });
  if (result.isError) return jsx('span', { children: 'Realm status unavailable · check /realm status in this chat.' });
  if (!result.data) return null;
  const { value: data, route } = result.data;
  const rows = Array.isArray(data.realms) ? data.realms.filter(row => row?.kind === data.kind) : [];
  const live = rows.find(row => row.state === 'live');
  const active = () => mounted.current && current(host, session, owner);
  async function act(arg) {
    if (busy.current || !active()) return;
    busy.current = true; setPending(true); setError('');
    try {
      const value = await dispatchOwned(host, session, owner, arg, { expected: route, active });
      if (!active()) return;
      if (arg === 'watch') {
        // Never store the capability in the query cache, DOM, logs or transcript.
        const url = checkedViewer(value.url, live.id);
        await ownedRoute(host, session, owner, route);
        if (active() && !await ctx.os.openExternal(url)) throw new Error('Viewer unavailable');
      } else await result.refetch();
    } catch { if (active()) setError('Request unavailable. Check /realm status before retrying.'); }
    finally { busy.current = false; if (mounted.current) setPending(false); }
  }
  const button = (label, arg) => jsx(Button, { type: 'button', size: 'micro', variant: 'ghost', disabled: pending,
    onClick: () => void act(arg), children: label }, arg);
  const held = data.permission?.state !== 'optional';
  const job = data.preparation;
  const setupRow = (probe, vm) => {
    if (probe?.ready !== false) return null;
    const kind = vm ? 'Omarchy VM' : 'Realm';
    const command = probe.package_command;
    return jsxs('div', { children: [
      jsx('span', { children: `${kind} not ready · ${vm ? 'hermes realms vm doctor' : 'hermes realms doctor'}` }),
      vm && jsx('span', { children: ' · Optional signed base: about 6.5 GB to download plus a virtual disk (40G by default); allow 15–30 minutes or longer.' }),
      command && jsxs('span', { children: [' · Administrator: ', jsx('code', { children: command }),
        jsx(Button, { size: 'micro', variant: 'ghost', onClick: async () => {
          try { if (active()) await navigator.clipboard.writeText(command); }
          catch { if (active()) setError('Clipboard unavailable; select and copy the displayed command.'); }
        }, children: 'Copy package command' })] }),
      !held && job?.state !== 'running' && button('Set up ' + kind, vm ? 'setup vm' : 'setup')
    ] }, kind);
  };
  return jsxs('div', { role: 'group', 'aria-label': 'Private desktop', className: 'flex flex-wrap items-center gap-1 text-xs', children: [
    jsx('span', { children: held ? 'Realm: review required · /realm review' : summary(data, live || rows[0]) }),
    setupRow(data.setup, false), setupRow(data.vm_setup, true),
    job && jsx('span', { role: 'status', children: `Setup: ${job.message}` }),
    !held && data.setup?.ready !== false && (!live || data.mode === 'host') && button('Use Realm', 'on realm --json'),
    !held && data.vm_setup?.ready !== false && (!live || data.mode === 'host') && button('Use Omarchy VM', 'on omarchy --json'),
    live && localViewer(route) && button('Watch in browser', 'watch'),
    !held && live && button('Stop', 'stop --json'), !held && data.mode === 'realm' && button('Disable', 'off --json'),
    error && jsx('span', { role: 'alert', children: error })] });
}

export default { id: 'hermes-realms', defaultEnabled: false, name: 'Realms',
  description: 'Controls for the focused conversation’s private desktop.',
  register(ctx) {
    function Composer() {
      const session = useComposerSession(), owner = useValue(host.state.focusedSessionOwner);
      const stored = useValue(host.state.focusedStoredSessionId), live = useValue(host.state.focusedSessionId);
      if (!owner?.connectionId || !owner.profile || !live || !stored || session.sessionId !== live || session.storedSessionId !== stored) return null;
      return jsx(Controls, { ctx, session, owner }, JSON.stringify([owner.connectionId, owner.profile, stored, live]));
    }
    ctx.register({ id: 'realm-controls', area: COMPOSER_AREAS.top, render: Composer });
    ctx.registerSettingsPage({ id: 'management', title: 'Realms', render: ProfileHelp });
  }
};
