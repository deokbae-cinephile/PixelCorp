import { afterEach, describe, expect, it, vi } from 'vitest';
import { subscribePush } from '../services/push';
import { api } from '../services/api';

vi.mock('../services/api', () => ({ api: { subscribePush: vi.fn() } }));

/** 이미 있는 구독(그 구독을 만든 서버 키의 바이트)을 가진 브라우저 */
const browserWith = (key: number[] | null) => {
  const old = key && {
    options: { applicationServerKey: new Uint8Array(key).buffer },
    unsubscribe: vi.fn().mockResolvedValue(true),
    toJSON: () => ({ endpoint: 'old' })
  };
  const subscribe = vi.fn().mockResolvedValue({ toJSON: () => ({ endpoint: 'new' }) });
  const registration = { pushManager: { getSubscription: vi.fn().mockResolvedValue(old), subscribe } };
  vi.stubGlobal('navigator', { serviceWorker: { register: vi.fn(), ready: Promise.resolve(registration) } });
  return { old, subscribe };
};

describe('subscribePush', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  // 'AQID'는 바이트 1, 2, 3이다
  it('같은 서버 키로 만든 구독은 그대로 쓴다', async () => {
    const { old, subscribe } = browserWith([1, 2, 3]);
    await subscribePush('AQID');
    expect(old?.unsubscribe).not.toHaveBeenCalled();
    expect(subscribe).not.toHaveBeenCalled();
    expect(api.subscribePush).toHaveBeenCalledWith({ endpoint: 'old' });
  });

  it('서버 키가 바뀌었으면 옛 구독을 버리고 새로 만든다', async () => {
    const { old, subscribe } = browserWith([9, 9, 9]);
    await subscribePush('AQID');
    expect(old?.unsubscribe).toHaveBeenCalled();
    expect(subscribe).toHaveBeenCalledWith({ userVisibleOnly: true, applicationServerKey: new Uint8Array([1, 2, 3]) });
    expect(api.subscribePush).toHaveBeenCalledWith({ endpoint: 'new' });
  });
});
