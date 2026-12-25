// 웹 푸시 구독 (홈 화면에 설치한 웹앱에서만 안내한다)
import { api } from './api';

export const pushSupported = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;

/** 설치한 웹앱으로 열었는지 (iOS Safari는 display-mode 대신 navigator.standalone을 쓴다) */
export const isInstalled = () =>
  (window.matchMedia?.('(display-mode: standalone)').matches ?? false) || ('standalone' in navigator && navigator.standalone === true);

// 서버의 공개 키(base64url)를 브라우저가 받는 바이트로 바꾼다
const toBytes = (value: string) => {
  const raw = atob(value.replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(raw, c => c.charCodeAt(0));
};

/** 지금 서버 키로 만든 구독인지 (키를 읽을 수 없는 브라우저면 그대로 쓴다) */
const madeWith = (subscription: PushSubscription, key: Uint8Array) => {
  const current = subscription.options.applicationServerKey;
  if (!current) return true;
  const bytes = new Uint8Array(current);
  return bytes.length === key.length && bytes.every((b, i) => b === key[i]);
};

/** 서비스 워커를 등록하고 이 기기를 서버에 알린다 (권한을 받은 뒤에 부른다) */
export async function subscribePush(publicKey: string): Promise<void> {
  await navigator.serviceWorker.register('/sw.js');
  const registration = await navigator.serviceWorker.ready;
  const key = toBytes(publicKey);
  let subscription = await registration.pushManager.getSubscription();
  // 서버 키가 바뀌면 옛 구독으로는 푸시가 거절되므로 버리고 새로 만든다
  if (subscription && !madeWith(subscription, key)) {
    await subscription.unsubscribe();
    subscription = null;
  }
  subscription ??= await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  await api.subscribePush(subscription.toJSON());
}
