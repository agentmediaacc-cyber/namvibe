// This worker never intercepts requests or caches member pages.
self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('push', event => {
  const data = event.data?.json();
  const test = data?.test === true;
  if (!test && (!Number.isSafeInteger(data?.call) || data.call < 1)) return;
  const expired = Date.now() >= data.expires * 1000;
  const kind = ({voice:'audio',video:'video',group:'group'})[data?.call_type] || '';
  const title = test ? 'NamVibe call alert test' : (expired ? 'Missed ' : 'Incoming ') + (kind ? kind + ' call' : 'NamVibe call');
  event.waitUntil(self.registration.showNotification(title, {
    body: test ? 'Your phone received the test. Tap for sound settings help.' : expired ? 'View call history' : 'Tap to open call',
    icon: '/static/nv192.png', tag: test ? 'nv-device-test' : 'call-' + data.call, data, silent: false,
    vibrate: [400, 150, 400, 500, 400, 150, 400], requireInteraction: !test && !expired
  }));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  const data = event.notification.data;
  const path = data.test ? '/calls#call-alerts' : Number.isSafeInteger(data?.call) && Date.now() < data.expires * 1000
    ? '/calls/incoming/' + data.call : '/calls/history';
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type:'window',includeUncontrolled:true});
    const active = !data.test && windows.find(w => new URL(w.url).pathname === '/calls/active/' + data.call);
    if (active) return active.focus();
    const existing = windows.find(w => new URL(w.url).pathname === path.split('#')[0]);
    if (existing) return existing.focus();
    return self.clients.openWindow(new URL(path, self.location.origin).href);
  })());
});

self.addEventListener('message', event => {
  const id = event.data?.dismissCall;
  if (!Number.isSafeInteger(id)) return;
  event.waitUntil(self.registration.getNotifications({tag: 'call-' + id})
    .then(items => items.forEach(item => item.close())));
});
