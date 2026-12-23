import { describe, it, expect, vi } from 'vitest';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ApiIssue, ServerStatus } from '../services/api';
import { secretaryAlerts } from '../services/secretary';

vi.mock('../services/api', () => ({
  api: {
    getStatus: vi.fn().mockResolvedValue({ llm: 'unhealthy', current: null, queued: [], deliveries: [] }),
    getKickoffQuestions: vi.fn().mockResolvedValue([]),
    createIssue: vi.fn(),
    getRepoHealth: vi.fn().mockResolvedValue({
      checked_at: '',
      repos: [{ repo: 'deokbae-cinephile/movie', url: '', version: null, release: null, open_pull_count: 0, latest_pull: null, ci: 'failure', level: '심각', findings: [{ level: '심각', text: 'main 브랜치 CI 실패' }] }]
    })
  }
}));

import { Secretary } from '../components/Secretary';
import { api } from '../services/api';

const issue = (id: number, stage: string, priority: ApiIssue['priority'] = '보통'): ApiIssue => ({
  id, title: `이슈 ${id}`, stage, repo: 'deokbae-cinephile/CineHouse', labels: [], priority
});

const idle: ServerStatus = { llm: 'healthy', current: null, queued: [], deliveries: [] };
const base = { statusFailed: false, wsDown: false, now: 0 };

describe('secretaryAlerts', () => {
  it('문제가 없으면 알림이 없다', () => {
    expect(secretaryAlerts({ ...base, issues: [issue(1, 'pending')], status: idle })).toEqual([]);
  });

  it('개발 칸에 있지만 처리 중인 작업이 없으면 병목으로 알린다', () => {
    const alerts = secretaryAlerts({ ...base, issues: [issue(1, 'development')], status: idle });
    expect(alerts).toEqual([expect.objectContaining({ kind: '병목', text: expect.stringContaining('CineHouse#1') })]);
  });

  it('PR 감시 중이거나 줄 서 있는 이슈는 멈춘 것으로 보지 않는다', () => {
    const status = { ...idle, queued: ['deokbae-cinephile/CineHouse#1'], deliveries: ['deokbae-cinephile/CineHouse#2'] };
    expect(secretaryAlerts({ ...base, issues: [issue(1, 'planning'), issue(2, 'development')], status })).toEqual([]);
  });

  it('오래 실행 중인 단계는 지연으로 알린다', () => {
    const status = { ...idle, current: { repo: 'deokbae-cinephile/CineHouse', issue: 1, stage: 'development', started_at: 0 } };
    const alerts = secretaryAlerts({ ...base, now: 45 * 60 * 1000, issues: [issue(1, 'development')], status });
    expect(alerts).toEqual([expect.objectContaining({ kind: '병목', text: expect.stringContaining('45분째') })]);
  });

  it('오래 걸리는 PR 감시와 GitHub 요청 한도 임박을 알린다', () => {
    const status = { ...idle, deliveries: ['deokbae-cinephile/CineHouse#1'], delivery_since: { 'deokbae-cinephile/CineHouse#1': 0 }, github_remaining: 50 };
    const alerts = secretaryAlerts({ ...base, now: 40 * 60 * 1000, issues: [issue(1, 'development')], status });
    expect(alerts.map(a => a.kind)).toEqual(['이상', '병목']);
    expect(alerts[0].text).toContain('50회');
    expect(alerts[1].text).toContain('CineHouse#1의 PR 감시');
  });

  it('알림마다 이동할 곳을 담는다: 답을 기다리는 질문은 착수 질문 패널, 이슈는 그 카드. 점검 심각·경고는 등록할 항목을 담는다', () => {
    const health = {
      checked_at: '',
      repos: (['심각', '주의'] as const).map((level, i) => ({
        repo: `deokbae-cinephile/r${i}`, url: '', version: null, release: null, open_pull_count: 0, latest_pull: null, ci: null, level,
        findings: [{ level, text: `항목${i}` }]
      }))
    };
    const waiting = [{ repo: 'deokbae-cinephile/CineHouse', id: 3 }];
    const alerts = secretaryAlerts({ ...base, issues: [issue(3, 'kickoff'), issue(1, 'development')], status: idle, health, waiting });
    expect(alerts.map(a => [a.kind, a.target])).toEqual([
      ['긴급', { anchor: 'kickoff-panel' }],
      ['병목', { anchor: 'issue-deokbae-cinephile--CineHouse-1' }],
      ['점검', undefined]
    ]);
    expect(alerts[2].text).toBe('r0 심각: 항목0');
    expect(alerts[2].finding).toMatchObject({ repo: 'deokbae-cinephile/r0', level: '심각', text: '항목0' });
  });

  it('점검 항목이 이미 이슈로 등록됐거나 24시간 안에 처리됐으면 알리지 않고, 아무도 안 맡은 항목만 알린다', () => {
    const now = Date.parse('2026-12-15T07:00:00Z');
    const repo = 'deokbae-cinephile/CineHouse';
    const health = {
      checked_at: '',
      repos: [{
        repo, url: '', version: null, release: null, open_pull_count: 0, latest_pull: null, ci: null, level: '심각' as const,
        findings: [
          { level: '심각' as const, text: '의존성 보안 경고 높음 이상 4건' },
          { level: '경고' as const, text: '의존성 보안 경고 보통 14건' },
          { level: '경고' as const, text: 'main 브랜치에 CI 검사가 없습니다 (자동 병합의 안전장치가 없음)' }
        ]
      }]
    };
    const handled: ApiIssue = { ...issue(14, 'closed', '높음'), body: '<!-- inspection: 의존성 보안 경고 높음 이상 N건 -->', closed_at: '2026-12-15T04:00:00Z' };
    const open: ApiIssue = { ...issue(15, 'development'), body: '<!-- inspection: 의존성 보안 경고 보통 N건 -->' };
    const alerts = secretaryAlerts({ ...base, now, issues: [handled, open], status: { ...idle, deliveries: [`${repo}#15`] }, health });
    expect(alerts).toEqual([expect.objectContaining({ kind: '점검', text: 'CineHouse 경고: main 브랜치에 CI 검사가 없습니다 (자동 병합의 안전장치가 없음)' })]);

    // 셋 다 맡겨져 있으면 점검 알림이 없다
    const ci: ApiIssue = { ...issue(16, 'development'), body: '<!-- inspection: main 브랜치에 CI 검사가 없습니다 -->' };
    const none = secretaryAlerts({ ...base, now, issues: [handled, open, ci], status: { ...idle, deliveries: [`${repo}#15`, `${repo}#16`] }, health });
    expect(none.filter(a => a.kind === '점검')).toEqual([]);
  });

  it('이상을 긴급보다 먼저 알린다 (LLM 꺼짐, 답 대기, 중요도 높음)', () => {
    const waiting = [{ repo: 'deokbae-cinephile/CineHouse', id: 3 }];
    const alerts = secretaryAlerts({ ...base, issues: [issue(3, 'kickoff'), issue(4, 'pending', '높음')], status: { ...idle, llm: 'unhealthy' }, waiting });
    expect(alerts.map(a => a.kind)).toEqual(['이상', '긴급', '긴급']);
    expect(alerts[1].text).toBe('개발자가 답을 기다리는 이슈 1건: CineHouse#3');
  });

  it('멈춘 이슈는 긴급으로 한 번만 알린다 (곧 자동으로 다시 시작한다는 병목 알림은 내지 않는다)', () => {
    const stopped = { ...issue(5, 'qa'), stopped: true };
    const alerts = secretaryAlerts({ ...base, issues: [stopped], status: idle });
    expect(alerts.map(a => [a.kind, a.target?.anchor])).toEqual([['긴급', 'issue-deokbae-cinephile--CineHouse-5']]);
    expect(alerts[0].text).toContain('멈춘 이슈 1건: CineHouse#5');
  });

  it('개발은 실행 제한(40분)보다 긴 45분부터, 착수는 30분부터 지연으로 알린다', () => {
    const at = (stage: string, minutes: number) =>
      secretaryAlerts({ ...base, now: minutes * 60_000, issues: [issue(1, stage)], status: { ...idle, current: { repo: 'deokbae-cinephile/CineHouse', issue: 1, stage, started_at: 0 } } });
    expect(at('development', 44)).toEqual([]);
    expect(at('development', 45)).toHaveLength(1);
    expect(at('kickoff', 30)).toHaveLength(1);
  });

  it('오래 걸리는 새 프로젝트 준비는 PR 감시가 아니라 준비로 알린다', () => {
    const key = 'deokbae-cinephile/CineHouse#1';
    const status = { ...idle, deliveries: [key], preparing: [key], delivery_since: { [key]: 0 } };
    const alerts = secretaryAlerts({ ...base, now: 40 * 60_000, issues: [issue(1, 'pending')], status });
    expect(alerts.map(a => a.text)).toEqual(['CineHouse의 새 프로젝트 준비가 40분째 진행 중입니다.']);
  });

  it('앞 차례를 기다리는 ROADMAP 작업과 보류한 이슈는 병목으로 알리지 않는다', () => {
    const item = (id: number, stage: string, order: number, parent = 9): ApiIssue => ({ ...issue(id, stage), body: `<!-- plan-item: parent=${parent} order=${order} -->` });
    const held: ApiIssue = { ...issue(5, 'development'), labels: ['stage/development', 'status/hold'] };
    const status = { ...idle, deliveries: ['deokbae-cinephile/CineHouse#1'] };
    expect(secretaryAlerts({ ...base, issues: [item(1, 'qa', 1), item(2, 'development', 2), held], status })).toEqual([]);
    // 앞 차례가 끝났거나 다른 계획의 작업이면 기다릴 것이 없으므로 알린다
    const alerts = secretaryAlerts({ ...base, issues: [item(1, 'closed', 1), item(3, 'qa', 1, 8), item(2, 'development', 2)], status: { ...idle, deliveries: ['deokbae-cinephile/CineHouse#3'] } });
    expect(alerts.map(a => a.target?.anchor)).toEqual(['issue-deokbae-cinephile--CineHouse-2']);
  });
});

describe('Secretary', () => {
  it('비서 버튼을 누르면 알림 목록이 열리고 Escape로 닫힌다', async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    render(<Secretary issues={[]} wsDown={false} onNavigate={onNavigate} onOpenSettings={vi.fn()} />);

    const button = await screen.findByRole('button', { name: '비서: 알림 2건' });
    expect(button).toHaveAttribute('aria-expanded', 'false');

    await user.click(button);
    expect(screen.getByRole('region', { name: '비서 알림' })).toHaveTextContent('LM Studio');

    await user.keyboard('{Escape}');
    expect(screen.queryByRole('region', { name: '비서 알림' })).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('점검 알림에서 바로 이슈를 등록하고, 등록하면 등록됨으로 바뀐다', async () => {
    const user = userEvent.setup();
    vi.mocked(api.createIssue).mockResolvedValueOnce({ number: 21, title: '[점검]', body: '', existing: false });
    render(<Secretary issues={[]} wsDown={false} onNavigate={vi.fn()} onOpenSettings={vi.fn()} />);
    await user.click(await screen.findByRole('button', { name: /^비서: 알림 2건/ }));
    const panel = screen.getByRole('region', { name: '비서 알림' });
    // 알림마다 칸이 나뉜다
    expect(within(panel).getAllByRole('listitem').length).toBe(2);
    await user.click(within(panel).getByRole('button', { name: /이슈 등록$/ }));
    expect(api.createIssue).toHaveBeenCalledWith('deokbae-cinephile/movie', expect.stringMatching(/^\[점검\] /), expect.stringContaining('<!-- inspection:'), '높음');
    expect(await within(panel).findByText('등록됨 movie#21')).toBeInTheDocument();
  });

  it('비서 아래 설정 버튼을 누르면 설정 창을 연다', async () => {
    const user = userEvent.setup();
    const onOpenSettings = vi.fn();
    render(<Secretary issues={[]} wsDown={false} onNavigate={vi.fn()} onOpenSettings={onOpenSettings} />);
    await user.click(screen.getByRole('button', { name: '설정' }));
    expect(onOpenSettings).toHaveBeenCalled();
  });

  it('알림 목록을 연 채로 다른 곳을 누르면 닫힌다 (목록 안을 누르면 그대로)', async () => {
    const user = userEvent.setup();
    render(
      <>
        <button type="button">다른 영역</button>
        <Secretary issues={[]} wsDown={false} onNavigate={vi.fn()} onOpenSettings={vi.fn()} />
      </>
    );
    await user.click(await screen.findByRole('button', { name: /^비서: 알림 2건/ }));
    const panel = screen.getByRole('region', { name: '비서 알림' });

    await user.click(panel);
    expect(screen.getByRole('region', { name: '비서 알림' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '다른 영역' }));
    expect(screen.queryByRole('region', { name: '비서 알림' })).not.toBeInTheDocument();
  });

  it('처리 중인 작업이 없다는 알림은 이어진 두 번의 조회에서 모두 없을 때만 낸다 (카드를 옮긴 직후 거짓 알림)', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.mocked(api.getStatus).mockResolvedValue(idle);
      vi.mocked(api.getRepoHealth).mockResolvedValue({ checked_at: '', repos: [] });
      const props = { wsDown: false, onNavigate: vi.fn(), onOpenSettings: vi.fn() };
      const { rerender } = render(<Secretary issues={[issue(1, 'pending')]} {...props} />);
      await act(() => vi.advanceTimersByTimeAsync(31_000));
      rerender(<Secretary issues={[issue(1, 'development')]} {...props} />);
      expect(screen.getByRole('button', { name: '비서: 알릴 문제가 없습니다' })).toBeInTheDocument();
      // 실시간 알림이 몰려 바로 이어서 읽은 것은 두 번으로 세지 않는다
      for (let i = 0; i < 3; i++) await act(async () => { window.dispatchEvent(new CustomEvent('ws-message')); });
      expect(screen.getByRole('button', { name: '비서: 알릴 문제가 없습니다' })).toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(31_000));
      expect(screen.getByRole('button', { name: '비서: 알림 1건' })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});
