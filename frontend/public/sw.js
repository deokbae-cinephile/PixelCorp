// 웹 푸시 전용 서비스 워커 (캐시는 하지 않는다)
self.addEventListener('push', event => {
  const data = event.data ? event.data.json() : {};
  // iOS는 푸시마다 알림을 보여야 구독이 유지된다
  event.waitUntil(
    self.registration.showNotification(data.title || '알림', { body: data.body || '', tag: data.id, icon: '/favicon.png', data: { id: data.id } })
  );
});

// 알림을 누르면 열린 창을 앞으로 가져와 그 알림을 짚고, 없으면 새로 연다
self.addEventListener('notificationclick', event => {
  event.notification.close();
  const id = event.notification.data?.id;
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
      if (list.length === 0) return self.clients.openWindow(id ? `/?alert=${encodeURIComponent(id)}` : '/');
      list[0].postMessage({ type: 'focus-alert', id });
      return list[0].focus();
    })
  );
});
