import { Button, COMPOSER_AREAS, host, useComposerSession, useQuery, useQueryClient, useValue } from '@hermes/plugin-sdk';
import { useEffect, useRef, useState } from 'react';
import { jsx, jsxs } from 'react/jsx-runtime';
import { checkedViewer, current, discoverRoute, dispatchOwned, localViewer, ownedRoute, readStatus } from './routing.js';
import { ProfileHelp } from './profile-help.js';

function summary(data, row) {
  const name = data.kind === 'omarchy-vm' ? 'Omarchy VM' : 'Realm';
  if (data.mode === 'host') return row?.state === 'live' ? `${name} disabled · still running` : 'Private desktop disabled';
  const failed = data.failed_requested_kind === 'omarchy-vm' ? 'Omarchy VM' : 'Realm';
  if (data.failed_requested_kind) return `${failed} request failed · ${row ? `${name} ${row.state}` : data.selected_kind ? `${name} selected` : 'none selected'}`;
  if (!row) return data.selected_kind ? `${name} selected · starts when needed` : 'Private desktop available · none selected';
  return `${name} · ${row.state}${row.controlled ? ' · you have control' : ''}`;
}

// Reserve a single line only on a backend that registered /realm. Long package
// commands stay accessible by scrolling instead of wrapping above the input.
const rowProps = { role: 'group', 'aria-label': 'Private desktop',
  className: 'flex h-7 min-w-0 items-center gap-1 overflow-x-auto whitespace-nowrap text-xs' };
const failureLimit = 3;

function Controls({ ctx, session, owner, expected, recheckCommand }) {
  const mounted = useRef(false), busy = useRef(false);
  const [pending, setPending] = useState(false), [error, setError] = useState('');
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const client = useQueryClient();
  const result = useQuery({
    queryKey: ['hermes-realms', owner.connectionId, owner.profile, expected.targetProfile, expected.mode, session.storedSessionId, session.sessionId],
    queryFn: async ({ signal, queryKey }) => {
      try { return await readStatus(host, session, owner, expected, signal); }
      catch (err) {
        if (signal.aborted || !current(host, session, owner)) throw err;
        // Count completed polls, not renders or a retry cycle's transient flags.
        const last = client.getQueryData(queryKey);
        if (!last?.failures) void recheckCommand({ cancelRefetch: false });
        return { ...last, failures: Math.min(failureLimit, (last?.failures || 0) + 1) };
      }
    }, retry: false, refetchInterval: 5000
  });
  const { value: data, route, failures } = result.data || {};
  if (failures === failureLimit || !data) return jsx('div', { ...rowProps, children:
    failures === failureLimit ? 'Realm status unavailable · check /realm status in this chat.' : null });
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
  const button = (label, arg, title) => jsx(Button, { title, type: 'button', size: 'micro', variant: 'ghost', disabled: pending,
    onClick: () => void act(arg), children: label }, arg);
  const held = data.permission?.state !== 'optional';
  const job = data.preparation;
  const missingRealm = data.setup?.ready === false, missingVm = data.vm_setup?.ready === false;
  const vm = missingVm && (!missingRealm || data.requested_kind === 'omarchy-vm');
  const probe = vm ? data.vm_setup : data.setup;
  const kind = vm ? 'Omarchy VM' : 'Realm';
  const command = probe?.package_command;
  const needsSetup = !held && (missingRealm || missingVm);
  // The backend exposes the missing prerequisites as the first sentence,
  // followed by longer CLI recovery instructions. Keep the full text on hover.
  const reason = probe?.message?.split(/\.\s|\.$/)[0].replace(/^.*?setup required:\s*/i, '').replace(/ \(run hermes realms install-driver in this profile\)/, '');
  return jsxs('div', { ...rowProps, children: [
    (held || !needsSetup || live || data.failed_requested_kind) && jsx('span', { children: held ? 'Realm: review required · /realm review' : summary(data, live || rows[0]) }),
    needsSetup && jsx('span', {title: probe.message, children: `${kind}: ${reason || 'setup required'}${missingRealm && missingVm ? ` · ${vm ? 'Realm' : 'Omarchy VM'} also needs setup` : ''}`}),
    needsSetup && command && jsxs('span', {children: [' · Administrator: ', jsx('code', {children: command}),
      jsx(Button, { size: 'micro', variant: 'ghost', onClick: async () => {
        try { if (active()) await navigator.clipboard.writeText(command); }
        catch { if (active()) setError('Clipboard unavailable; select and copy the displayed command.'); }
      }, children: 'Copy package command' })]}),
    needsSetup && vm && !command && job?.state !== 'running' && jsx('span', {children: '· optional 6.5 GB download'}),
    needsSetup && !command && job?.state !== 'running' && button('Set up ' + kind, vm ? 'setup vm' : 'setup',
      vm ? 'Optional signed base: about 6.5 GB plus a virtual disk; allow 15–30 minutes or longer.' : undefined),
    job && jsx('span', { role: 'status', children: `Setup: ${job.message}` }),
    !held && data.setup?.ready !== false && (!live || data.mode === 'host') && button('Use Realm', 'on realm --json'),
    !held && data.vm_setup?.ready !== false && (!live || data.mode === 'host') && button('Use Omarchy VM', 'on omarchy --json'),
    live && localViewer(route) && button('Watch in browser', 'watch'),
    !held && live && button('Stop', 'stop --json'), !held && data.mode === 'realm' && button('Disable', 'off --json'),
    error && jsx('span', { role: 'alert', children: error })] });
}

function AvailableControls(props) {
  const { owner, session } = props;
  const { data: expected, refetch: recheckCommand } = useQuery({
    queryKey: ['hermes-realms-command', owner.connectionId, owner.profile, session.storedSessionId, session.sessionId],
    queryFn: ({ signal }) => discoverRoute(host, session, owner, signal), retry: false, refetchInterval: 60000
  });
  return expected ? jsx(Controls, { ...props, expected, recheckCommand }, JSON.stringify([expected.targetProfile, expected.mode])) : null;
}

export default { id: 'hermes-realms', defaultEnabled: false, name: 'Realms',
  description: 'Controls for the focused conversation’s private desktop.',
  register(ctx) {
    function Composer() {
      const session = useComposerSession(), owner = useValue(host.state.focusedSessionOwner);
      const stored = useValue(host.state.focusedStoredSessionId), live = useValue(host.state.focusedSessionId);
      if (!owner?.connectionId || !owner.profile || !live || !stored || session.sessionId !== live || session.storedSessionId !== stored) return null;
      return jsx(AvailableControls, { ctx, session, owner }, JSON.stringify([owner.connectionId, owner.profile, stored, live]));
    }
    ctx.register({ id: 'realm-controls', area: COMPOSER_AREAS.top, render: Composer });
    ctx.registerSettingsPage({ id: 'management', title: 'Realms', render: ProfileHelp });
  }
};
