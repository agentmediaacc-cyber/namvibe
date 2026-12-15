// This worker never intercepts requests or caches member pages.
self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('push', event => {
  const data = event.data?.json();
  if (!Number.isSafeInteger(data?.call) || data.call < 1) return;
  const expired = Date.now() >= data.expires * 1000;
  event.waitUntil(self.registration.showNotification(expired ? 'Missed NamVibe call' : 'Incoming NamVibe call', {
    body: expired ? 'Tap to see call history.' : 'Tap to answer or decline.',
    icon: '/static/nv192.png', tag: 'call-' + data.call, data,
    vibrate: [300, 150, 300, 150, 300], requireInteraction: !expired
  }));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  const data = event.notification.data;
  const path = Number.isSafeInteger(data?.call) && Date.now() < data.expires * 1000
    ? '/calls/incoming/' + data.call : '/calls/history';
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type:'window',includeUncontrolled:true});
    const active = windows.find(w => new URL(w.url).pathname === '/calls/active/' + data.call);
    if (active) return active.focus();
    const existing = windows.find(w => new URL(w.url).pathname === path);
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
