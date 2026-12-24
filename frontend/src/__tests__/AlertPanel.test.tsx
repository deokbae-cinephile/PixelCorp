import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AlertPanel } from '../components/AlertPanel';
import { api, type Alert } from '../services/api';

vi.mock('../services/api', () => ({ api: { getAlerts: vi.fn(), createIssue: vi.fn(), subscribePush: vi.fn() } }));

const stopped: Alert = { id: 'stopped', kind: '긴급', text: '멈춘 이슈 1건: app#1', anchor: 'issue-o--app-1', finding: null };
const finding: Alert = {
  id: 'finding:o/app:CI', kind: '점검', text: 'app 경고: CI 검사가 없습니다', anchor: null,
  finding: { repo: 'o/app', level: '경고', text: 'CI 검사가 없습니다', checked_at: '' }
};
const give = (...alerts: Alert[]) => vi.mocked(api.getAlerts).mockResolvedValue({ alerts, pushKey: 'k' });

describe('AlertPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });
  afterEach(() => window.history.replaceState(null, '', '/'));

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
