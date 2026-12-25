import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AlertPanel } from '../components/AlertPanel';
import { api, type Alert, type AlertList } from '../services/api';
import { findingKey } from '../services/inspection';
import { isInstalled, pushSupported, subscribePush } from '../services/push';

vi.mock('../services/api', () => ({ api: { getAlerts: vi.fn(), createIssue: vi.fn(), subscribePush: vi.fn() } }));
vi.mock('../services/push', () => ({ pushSupported: vi.fn(() => false), isInstalled: vi.fn(() => false), subscribePush: vi.fn() }));

const stopped: Alert = { id: 'stopped', kind: '긴급', text: '멈춘 이슈 1건: app#1', anchor: 'issue-o--app-1', finding: null };
const finding: Alert = {
  id: 'finding:o/app:CI', kind: '점검', text: 'app 경고: CI 검사가 없습니다', anchor: null,
  finding: { repo: 'o/app', level: '경고', text: 'CI 검사가 없습니다', checked_at: '' }
};
const give = (...alerts: Alert[]) => vi.mocked(api.getAlerts).mockResolvedValue({ alerts, pushKey: 'k' });

describe('AlertPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(pushSupported).mockReturnValue(false);
    vi.mocked(isInstalled).mockReturnValue(false);
    localStorage.clear();
  });
  afterEach(() => {
    // 화면을 먼저 치운다: 정리 코드가 바꿔 둔 전역(navigator)을 쓴다
    cleanup();
    vi.unstubAllGlobals();
    window.history.replaceState(null, '', '/');
  });

  /** 응답 시점을 테스트가 정하는 조회 */
  const pending = () => {
    let resolve: (v: AlertList) => void = () => {};
    let reject: (e: Error) => void = () => {};
    vi.mocked(api.getAlerts).mockReturnValueOnce(new Promise((ok, no) => { resolve = ok; reject = no; }));
    return { give: (...alerts: Alert[]) => resolve({ alerts, pushKey: 'k' }), fail: () => reject(new Error('500')) };
  };

  it('첫 조회가 끝나기 전에는 알림이 없다고 말하지 않는다', async () => {
    const first = pending();
    render(<AlertPanel wsDown={false} onNavigate={vi.fn()} />);
    expect(screen.getByRole('status')).toHaveTextContent('불러오는 중');
    expect(screen.queryByText(/막힌 곳이 없습니다/)).not.toBeInTheDocument();
    await act(async () => first.give());
    expect(screen.getByText(/막힌 곳이 없습니다/)).toBeInTheDocument();
  });

  it('늦게 온 앞 조회의 응답이 새 조회의 실패를 덮지 않는다', async () => {
    const first = pending();
    const second = pending();
    render(<AlertPanel wsDown={false} onNavigate={vi.fn()} />);
    window.dispatchEvent(new Event('ws-message'));
    await act(async () => second.fail());
    await act(async () => first.give());
    expect(screen.getByText(/알림을 받지 못했습니다/)).toBeInTheDocument();
  });

  it('열린 앱에서 푸시를 누르면 새 목록을 받은 뒤 그 알림에 초점을 준다', async () => {
    const worker = new EventTarget();
    vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { serviceWorker: worker }));
    give(finding);
    render(<AlertPanel wsDown={false} onNavigate={vi.fn()} />);
    await screen.findByText(/CI 검사가 없습니다/);
    const next = pending();
    await act(async () => { worker.dispatchEvent(new MessageEvent('message', { data: { type: 'focus-alert', id: 'stopped' } })); });
    await act(async () => next.give(finding, stopped));
    await waitFor(() => expect(screen.getByText(/멈춘 이슈/).closest('li')).toHaveFocus());
  });

  it('푸시 두 개를 잇달아 누르면 앞 조회가 늦게 끝나도 마지막 알림에 초점이 남는다', async () => {
    const worker = new EventTarget();
    vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { serviceWorker: worker }));
    give(finding, stopped);
    render(<AlertPanel wsDown={false} onNavigate={vi.fn()} />);
    await screen.findByText(/CI 검사가 없습니다/);
    const tap = (id: string) => worker.dispatchEvent(new MessageEvent('message', { data: { type: 'focus-alert', id } }));
    const [first, second] = [pending(), pending()];
    await act(async () => { tap(finding.id); tap('stopped'); });
    await act(async () => second.give(finding, stopped));
    await act(async () => first.give(finding, stopped));
    expect(screen.getByText(/멈춘 이슈/).closest('li')).toHaveFocus();
  });

  it('권한을 허용했는데 등록이 실패하면 다시 시도할 수 있다', async () => {
    const requestPermission = vi.fn().mockResolvedValue('granted');
    vi.stubGlobal('Notification', { permission: 'default', requestPermission });
    vi.mocked(pushSupported).mockReturnValue(true);
    vi.mocked(isInstalled).mockReturnValue(true);
    vi.mocked(subscribePush).mockRejectedValueOnce(new Error('500')).mockResolvedValue(undefined);
    give();
    const user = userEvent.setup();
    render(<AlertPanel wsDown={false} onNavigate={vi.fn()} />);
    await user.click(await screen.findByRole('button', { name: '푸시 알림 받기' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('푸시 알림을 켜지 못했습니다');
    await user.click(screen.getByRole('button', { name: '푸시 알림 받기' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: '푸시 알림 받기' })).not.toBeInTheDocument());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    // 권한은 한 번만 묻는다
    expect(requestPermission).toHaveBeenCalledTimes(1);
  });

  it('점검 항목의 열쇠는 서버(Python)처럼 전각 숫자도 N으로 바꾼다', () => {
    expect(findingKey('release-１２ 브랜치 CI가 3.5일째 실패')).toBe('release-N 브랜치 CI가 N일째 실패');
  });

  it('알림을 누르면 그 위치로 이동한다', async () => {
    give(stopped);
    const go = vi.fn();
    render(<AlertPanel wsDown={false} onNavigate={go} />);
    await userEvent.setup().click(await screen.findByRole('button', { name: /멈춘 이슈/ }));
    expect(go).toHaveBeenCalledWith('issue-o--app-1');
  });

  it('점검 항목을 바로 이슈로 등록한다', async () => {
    give(finding);
    vi.mocked(api.createIssue).mockResolvedValue({ number: 3 } as Awaited<ReturnType<typeof api.createIssue>>);
    render(<AlertPanel wsDown={false} onNavigate={vi.fn()} />);
    await userEvent.setup().click(await screen.findByRole('button', { name: /이슈 등록/ }));
    expect(await screen.findByText('등록됨 app#3')).toBeInTheDocument();
    expect(vi.mocked(api.createIssue).mock.calls[0]).toEqual(['o/app', '[점검] CI 검사가 없습니다', expect.stringContaining('<!-- inspection:'), '보통']);
  });

  it('푸시를 누르고 들어오면 그 알림에 초점을 준다', async () => {
    window.history.replaceState(null, '', '/?alert=stopped');
    give(finding, stopped);
    render(<AlertPanel wsDown={false} onNavigate={vi.fn()} />);
    const region = screen.getByRole('region', { name: '알림' });
    await waitFor(() => expect(within(region).getByText(/멈춘 이슈/).closest('li')).toHaveFocus());
    expect(window.location.search).toBe('');
  });

  it('서버에서 읽지 못하면 이상으로 알린다', async () => {
    vi.mocked(api.getAlerts).mockRejectedValue(new Error('500'));
    render(<AlertPanel wsDown onNavigate={vi.fn()} />);
    expect(await screen.findByText(/알림을 받지 못했습니다/)).toBeInTheDocument();
    expect(screen.getByText(/실시간 연결이 끊겼습니다/)).toBeInTheDocument();
  });
});
