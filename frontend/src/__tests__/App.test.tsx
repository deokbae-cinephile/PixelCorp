import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { render, screen, act, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../App';
import { api, issueCache, type ApiIssue, type IssueList } from '../services/api';

// 백엔드 API 클라이언트 목킹 (App이 실제 사용하는 서비스)
vi.mock('../services/api', () => ({
  PRIORITIES: ['높음', '보통', '낮음'],
  // 보관한 이슈 목록이 없는 첫 방문 상태로 둔다
  issueCache: { read: () => null, write: vi.fn() },
  api: {
    getIssues: vi.fn().mockResolvedValue({ issues: [], failedRepos: [] }),
    getStatus: vi.fn().mockResolvedValue({ llm: 'healthy', current: null, queued: [], deliveries: [] }),
    getRepos: vi.fn().mockResolvedValue([]),
    getAlerts: vi.fn().mockResolvedValue({ alerts: [], pushKey: 'k' }),
    getSettings: vi.fn().mockResolvedValue({
      roles: { developer: { model: 'q', preset: 'p' } },
      models: ['q'], presets: ['p'], defaults: { model: 'q', preset: 'p' }
    }),
    getKickoffQuestions: vi.fn().mockResolvedValue([]),
    getIssueActivity: vi.fn().mockResolvedValue({ comments: [], pulls: [] }),
    createIssue: vi.fn(),
    updateStage: vi.fn()
  }
}));

describe('App', () => {
  beforeEach(() => localStorage.clear());
  it('헤더에 로고가 표시된다', () => {
    render(<App />);
    // 로고는 앱 이름(.env의 APP_NAME, 없으면 프로젝트 폴더 이름)을 그대로 보인다
    expect(screen.getByRole('heading', { level: 1, name: new RegExp(`^${__APP_NAME__}\\s*설정$`) })).toBeInTheDocument();
    expect(__APP_NAME__).not.toBe('');
  });

  it('현황판 섹션이 표시된다', async () => {
    render(<App />);
    expect(await screen.findByLabelText('현황판')).toBeInTheDocument();
  });

  it('처음 불러오는 동안에는 헤더 아래 전체에 불러오는 중 화면만 보인다 (현황판이 0건처럼 보이지 않게)', async () => {
    let finish: (v: IssueList) => void = () => {};
    vi.mocked(api.getIssues).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    render(<App />);
    // 읽는 중임을 화면 읽기 프로그램에도 알린다
    expect(screen.getByText('대시보드를 불러오는 중...').closest('[role="status"]')).not.toBeNull();
    expect(screen.queryByLabelText('현황판')).not.toBeInTheDocument();
    await act(async () => finish({ issues: [], failedRepos: [] }));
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

  it('탭 없이 한 화면이고, 로고를 누르면 설정 창이 열린다', async () => {
    const user = userEvent.setup();
    render(<App />);
    expect(await screen.findByRole('region', { name: '현황판' })).toBeInTheDocument();
    expect(screen.queryByRole('tab')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: new RegExp(`^${__APP_NAME__}\\s*설정$`) }));
    expect(await screen.findByRole('dialog', { name: '설정' })).toBeInTheDocument();
  });

  it('알림은 현황판 위에 보인다', async () => {
    render(<App />);
    const board = await screen.findByRole('region', { name: '현황판' });
    const alerts = screen.getByRole('region', { name: '알림' });
    expect(alerts.compareDocumentPosition(board) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('이슈 등록 버튼은 우측 하단(40px), 맨 위로 버튼은 그 위에 둔다', () => {
    render(<App />);
    act(() => {
      Object.defineProperty(window, 'scrollY', { value: 500, configurable: true });
      window.dispatchEvent(new Event('scroll'));
    });
    expect(screen.getByRole('button', { name: '이슈 등록' })).toHaveClass('right-4', 'w-10', 'h-10');
    expect(screen.getByRole('button', { name: '맨 위로' })).toHaveClass('right-4', 'w-10', 'h-10');
    expect(screen.getByRole('button', { name: '맨 위로' }).style.bottom).toContain('2.5rem');
    act(() => {
      Object.defineProperty(window, 'scrollY', { value: 0, configurable: true });
    });
  });

  it('칸은 접고 펼 수 있고, 현황판에서 그 칸을 누르면 다시 펼친다', async () => {
    const user = userEvent.setup();
    render(<App />);
    const heading = await screen.findByRole('heading', { level: 2, name: '개발' });
    const column = heading.closest('details');
    expect(column).toHaveAttribute('open');
    await user.click(heading);
    expect(column).not.toHaveAttribute('open');
    await user.click(screen.getByRole('button', { name: /^개발 \d+,/ }));
    expect(column).toHaveAttribute('open');
  });
});

describe('App 당겨서 새로고침', () => {
  it('맨 위에서 아래로 당겼다 놓으면 이슈 목록을 다시 읽는다', async () => {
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

const issue = (id: number, stage: string, repo = 'o/movie'): ApiIssue => ({ id, title: `작업 ${id}`, stage, repo, labels: [], priority: '보통' });
// 현황판의 칸 이름은 "착수 1, …"처럼 개수를 담는다
const countOf = (name: string) => screen.getByRole('button', { name: new RegExp(`^${name} \\d+,`) }).getAttribute('aria-label')?.match(/\d+/)?.[0];
const wsMessage = (detail: unknown) => act(() => { window.dispatchEvent(new CustomEvent('ws-message', { detail })); });

describe('App 이슈 목록을 읽지 못했을 때', () => {
  beforeEach(() => vi.spyOn(console, 'error').mockImplementation(() => {}));
  afterEach(() => vi.restoreAllMocks());

  it('보여 줄 목록이 없으면 빈 보드 대신 실패를 알리고, 다시 시도하면 보드를 보인다', async () => {
    vi.mocked(api.getIssues).mockRejectedValueOnce(new Error('500'));
    render(<App />);
    expect(await screen.findByRole('alert')).toHaveTextContent('이슈 목록을 불러오지 못했습니다');
    expect(screen.queryByText('이슈가 없습니다')).not.toBeInTheDocument();
    vi.mocked(api.getIssues).mockResolvedValueOnce({ issues: [issue(1, 'qa')], failedRepos: [] });
    await userEvent.setup().click(screen.getByRole('button', { name: '다시 시도' }));
    expect(await screen.findByRole('button', { name: /^QA 1,/ })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('보관한 목록이 있으면 그대로 보이면서 실패를 알린다', async () => {
    vi.spyOn(issueCache, 'read').mockReturnValue([issue(1, 'development')]);
    vi.mocked(api.getIssues).mockRejectedValueOnce(new Error('500'));
    render(<App />);
    expect(await screen.findByRole('alert')).toHaveTextContent('이슈 목록을 불러오지 못했습니다');
    expect(countOf('개발')).toBe('1');
  });

  it('일부 저장소만 읽지 못하면 그 저장소의 보관한 카드를 남기고 알린다', async () => {
    vi.spyOn(issueCache, 'read').mockReturnValue([issue(1, 'development'), issue(2, 'pending', 'o/shop')]);
    vi.mocked(api.getIssues).mockResolvedValueOnce({ issues: [issue(1, 'qa')], failedRepos: ['o/shop'] });
    render(<App />);
    expect(await screen.findByRole('alert')).toHaveTextContent('shop의 이슈를 다 읽지 못해');
    expect(countOf('QA')).toBe('1');
    expect(countOf('대기')).toBe('1');
    // 다음에 열 때도 그 카드가 남아 있게 합친 목록을 보관한다
    expect(vi.mocked(issueCache.write).mock.lastCall?.[0].map(i => i.id)).toEqual([1, 2]);
  });
});

describe('App 실시간 갱신', () => {
  it('늦게 온 옛 목록이 새 목록을 덮지 않는다', async () => {
    const waiting: Array<(v: IssueList) => void> = [];
    vi.mocked(api.getIssues).mockResolvedValueOnce({ issues: [issue(1, 'kickoff')], failedRepos: [] });
    render(<App />);
    expect(await screen.findByRole('button', { name: /^착수 1,/ })).toBeInTheDocument();
    vi.mocked(api.getIssues).mockImplementation(() => new Promise(resolve => waiting.push(resolve)));
    wsMessage({ type: 'agent_finished', issue: 1, repo: 'o/movie' });
    await vi.waitFor(() => expect(waiting).toHaveLength(1));
    wsMessage({ type: 'issue_updated', issue_id: 1, repo: 'o/movie', new_stage: 'qa' });
    await vi.waitFor(() => expect(waiting).toHaveLength(2));
    await act(async () => waiting[1]({ issues: [issue(1, 'qa')], failedRepos: [] }));
    await act(async () => waiting[0]({ issues: [issue(1, 'kickoff')], failedRepos: [] }));
    expect(countOf('QA')).toBe('1');
    expect(countOf('착수')).toBe('0');
    vi.mocked(api.getIssues).mockResolvedValue({ issues: [], failedRepos: [] });
  });

  it('탭으로 돌아오면 이슈 목록과 착수 질문을 다시 읽는다', async () => {
    render(<App />);
    await screen.findByLabelText('현황판');
    vi.mocked(api.getIssues).mockClear();
    vi.mocked(api.getKickoffQuestions).mockClear();
    vi.mocked(api.getKickoffQuestions).mockResolvedValue([{ repo: 'o/movie', issue_number: 2, questions: [{ question: '색은?', options: ['a', 'b'], recommended: 0 }] }]);
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(api.getIssues).toHaveBeenCalled();
    expect(within(await screen.findByRole('region', { name: '착수 질문' })).getByRole('radio', { name: /^a/ })).toBeInTheDocument();
    vi.mocked(api.getKickoffQuestions).mockResolvedValue([]);
  });
});
