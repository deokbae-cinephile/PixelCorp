import { describe, it, expect, vi } from 'vitest';
import { render, screen, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../App';

// 백엔드 API 클라이언트 목킹 (App이 실제 사용하는 서비스)
vi.mock('../services/api', () => ({
  PRIORITIES: ['높음', '보통', '낮음'],
  HEALTH_LEVELS: ['심각', '경고', '주의', '정상'],
  // 보관한 이슈 목록이 없는 첫 방문 상태로 둔다
  issueCache: { read: () => null, write: vi.fn() },
  api: {
    getIssues: vi.fn().mockResolvedValue([]),
    getStatus: vi.fn().mockResolvedValue({ llm: 'healthy', current: null, queued: [], deliveries: [] }),
    getRepoHealth: vi.fn().mockResolvedValue({
      checked_at: '2026-12-15T01:00:00Z',
      repos: [
        {
          repo: 'deokbae-cinephile/CineHouse', url: 'https://github.com/deokbae-cinephile/CineHouse', version: '0.1.0', release: 'v0.1.0',
          open_pull_count: 0, latest_pull: { number: 9, title: '프로젝트 시작', url: 'https://github.com/x/pull/9', state: 'merged', created_at: '' },
          ci: 'failure', level: '심각', findings: [{ level: '심각', text: 'main 브랜치 CI 실패 (frontend)' }]
        }
      ]
    }),
    getRepos: vi.fn().mockResolvedValue([]),
    getKickoffQuestions: vi.fn().mockResolvedValue([]),
    getSettings: vi.fn().mockResolvedValue({
      roles: { planner: { model: 'q', preset: 'p' }, designer: { model: 'q', preset: 'p' }, developer: { model: 'q', preset: 'p' } },
      models: ['q'], presets: ['p'], defaults: { model: 'q', preset: 'p' }
    }),
    createIssue: vi.fn(),
    updateStage: vi.fn()
  }
}));

describe('App', () => {
  it('헤더에 로고가 표시된다', () => {
    render(<App />);
    // 로고는 앱 이름(.env의 APP_NAME, 없으면 프로젝트 폴더 이름)을 그대로 보인다
    expect(screen.getByText(__APP_NAME__)).toBeInTheDocument();
    expect(__APP_NAME__).not.toBe('');
  });

  it('현황판 섹션이 표시된다', async () => {
    render(<App />);
    expect(await screen.findByLabelText('현황판')).toBeInTheDocument();
  });

  it('처음 불러오는 동안에는 헤더 아래 전체에 불러오는 중 화면만 보인다 (현황판이 0건처럼 보이지 않게)', async () => {
    const { api } = await import('../services/api');
    let finish: (v: never[]) => void = () => {};
    vi.mocked(api.getIssues).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    render(<App />);
    // 읽는 중임을 화면 읽기 프로그램에도 알린다
    expect(screen.getByText('대시보드를 불러오는 중...').closest('[role="status"]')).not.toBeNull();
    expect(screen.queryByLabelText('현황판')).not.toBeInTheDocument();
    await act(async () => finish([]));
    expect(await screen.findByLabelText('현황판')).toBeInTheDocument();
  });

  it('이슈 등록 플로팅 버튼이 표시된다', () => {
    render(<App />);
    expect(screen.getByRole('button', { name: '이슈 등록' })).toBeInTheDocument();
  });

  it('맨 위로 버튼은 스크롤을 내렸을 때만 보인다', () => {
    render(<App />);
    expect(screen.queryByRole('button', { name: '맨 위로' })).not.toBeInTheDocument();
    act(() => {
      Object.defineProperty(window, 'scrollY', { value: 500, configurable: true });
      window.dispatchEvent(new Event('scroll'));
    });
    expect(screen.getByRole('button', { name: '맨 위로' })).toBeInTheDocument();
    act(() => {
      Object.defineProperty(window, 'scrollY', { value: 0, configurable: true });
      window.dispatchEvent(new Event('scroll'));
    });
    expect(screen.queryByRole('button', { name: '맨 위로' })).not.toBeInTheDocument();
  });

  it('헤더는 스크롤해도 맨 위에 고정된다', () => {
    render(<App />);
    expect(screen.getByRole('banner')).toHaveClass('sticky', 'top-0');
  });

  it('탭 없이 한 화면에 현황판과 보드를 보이고, 비서 아래 설정 버튼으로 설정 창을 연다', async () => {
    const user = userEvent.setup();
    render(<App />);
    expect(screen.queryByRole('tab')).not.toBeInTheDocument();
    expect(await screen.findByRole('region', { name: '현황판' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '설정' }));
    expect(await screen.findByRole('dialog', { name: '설정' })).toBeInTheDocument();
  });
});

describe('App 당겨서 새로고침', () => {
  it('맨 위에서 아래로 당겼다 놓으면 이슈 목록을 다시 읽는다', async () => {
    const { api } = await import('../services/api');
    render(<App />);
    await vi.waitFor(() => expect(api.getIssues).toHaveBeenCalled());
    const before = vi.mocked(api.getIssues).mock.calls.length;
    const touch = (type: string, y: number) =>
      act(() => {
        window.dispatchEvent(new TouchEvent(type, { touches: type === 'touchend' ? [] : [{ clientY: y } as Touch] }));
      });
    await touch('touchstart', 10);
    await touch('touchmove', 120);
    expect(screen.getByText('놓으면 새로 읽어요')).toBeInTheDocument();
    // 화면 내용이 손가락을 따라 내려오되, 고무줄처럼 당긴 거리보다 덜 내려온다 (높이를 바꾸지 않고 transform으로)
    const content = screen.getByTestId('pull-content');
    expect(content.style.transform).toBe('translate3d(0px, 55px, 0px)');
    await touch('touchend', 120);
    await vi.waitFor(() => expect(vi.mocked(api.getIssues).mock.calls.length).toBeGreaterThan(before));
    // 다 읽으면 끊김 없이 제자리로 미끄러져 돌아간다
    await vi.waitFor(() => expect(content.style.transform).toBe('translate3d(0px, 0px, 0px)'));
    expect(content.style.transition).toContain('transform');
  });

  it('당기는 동안에는 화면을 다시 그리지 않는다 (손가락이 움직일 때마다 대시보드 전체가 다시 그려져 끊겼다)', async () => {
    render(<App />);
    const touch = (type: string, y: number) =>
      act(() => {
        window.dispatchEvent(new TouchEvent(type, { touches: type === 'touchend' ? [] : [{ clientY: y } as Touch] }));
      });
    await touch('touchstart', 10);
    await touch('touchmove', 30);
    const content = screen.getByTestId('pull-content');
    const indicator = screen.getByText('당겨서 새로고침');
    await touch('touchmove', 50);
    await touch('touchmove', 70);
    // 같은 노드가 그대로 있고 위치만 바뀐다
    expect(screen.getByText('당겨서 새로고침')).toBe(indicator);
    expect(content.style.transform).toBe('translate3d(0px, 30px, 0px)');
    await touch('touchend', 70);
  });
});
