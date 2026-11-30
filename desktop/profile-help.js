import { jsx, jsxs } from 'react/jsx-runtime';

// Settings has no connection-qualified session context on the official SDK.
// Offer instructions, not ambient requests for profile data or destructive actions.
export function ProfileHelp() {
  const item = (label, command) => jsxs('li', { children: [label, ': ', jsx('code', { children: command })] });
  return jsxs('section', { children: [
    jsx('h2', { children: 'Private desktop setup and storage' }),
    jsx('p', { children: 'Run these commands on the Linux backend that owns the conversation, with its Hermes profile selected. Nothing is installed by opening this page.' }),
    jsxs('ul', { children: [
      item('Check the regular Realm', 'hermes realms doctor'),
      item('Install the pinned driver', 'hermes realms install-driver'),
      item('Check Omarchy VM prerequisites', 'hermes realms vm doctor'),
      item('Prepare the VM base image', 'hermes realms vm install'),
      item('Inspect VM storage and base image', 'hermes realms vm settings')
    ] }),
    jsx('p', { children: 'Use /realm status in the chat. Disable leaves a running desktop alone; Stop ends it and keeps the saved workspace. To delete a stopped workspace, use the owning profile’s interactive realms delete or realms vm delete command.' })
  ] });
}
