import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { StageBoard } from '../components/StageBoard';
import { api, type ApiIssue } from '../services/api';

// 백엔드 API 클라이언트 목킹 (StageBoard가 실제 사용하는 서비스)
vi.mock('../services/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../services/api')>();
  return {
    ...actual,
    api: {
      updateStage: vi.fn().mockResolvedValue(undefined),
      updatePriority: vi.fn().mockResolvedValue(undefined),
      startNextStage: vi.fn().mockResolvedValue(undefined),
      getIssueActivity: vi.fn().mockResolvedValue({
        comments: [{ user: 'bot', body: '🚚 PR #9을 올렸습니다.', created_at: '2026-12-14T06:00:00' }],
        pulls: [{ number: 9, url: 'https://github.com/o/r/pull/9', state: 'merged' }]
      })
    }
  };
});

const baseIssues: ApiIssue[] = [
  { id: 1, title: '낮은 일', stage: 'development', repo: 'acme/a', priority: '낮음', labels: [], body: '첫 줄\n둘째 줄' },
  { id: 2, title: '급한 일', stage: 'development', repo: 'acme/a', priority: '높음', labels: [] },
  { id: 1, title: '다른 저장소 일', stage: 'qa', repo: 'o/b', priority: '보통', labels: [] }
];

// 상태를 가진 부모 (App이 하는 일을 흉내)
function Harness({ initial }: { initial: ApiIssue[] }) {
  const [issues, setIssues] = useState(initial);
  return <StageBoard issues={issues} setIssues={setIssues} />;
}

describe('StageBoard', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });

  it('5개의 단계별 컬럼이 표시된다 (대기·착수·개발·QA·종료)', () => {
    render(<Harness initial={[]} />);
    for (const name of ['대기', '착수', '개발', 'QA', '종료']) {
      expect(screen.getByText(name, { exact: true })).toBeInTheDocument();
    }
    // 옛 단계 이름(기획, 디자인, 기획 및 디자인, 개발 및 배포, 배포)은 더 이상 없다
    for (const name of ['기획', '디자인', '기획 및 디자인', '개발 및 배포', '배포']) {
      expect(screen.queryByText(name)).not.toBeInTheDocument();
    }
  });

  it('대시보드 영역이 접근성 이름과 함께 표시된다', () => {
    render(<Harness initial={[]} />);
    expect(screen.getByRole('region', { name: '대시보드' })).toBeInTheDocument();
  });

  it('이슈가 없을 때 빈 상태 메시지를 표시한다', () => {
    render(<Harness initial={[]} />);
    expect(screen.getAllByText('이슈가 없습니다').length).toBeGreaterThan(0);
  });

  it('같은 칸에서는 중요도가 높은 이슈가 위에 온다', () => {
    render(<Harness initial={baseIssues} />);
    const cards = screen.getAllByRole('group');
    const developing = cards.filter(c => c.getAttribute('aria-label')?.includes('급한 일') || c.getAttribute('aria-label')?.includes('낮은 일'));
    expect(developing[0]).toHaveAccessibleName('이슈 a#2: 급한 일');
  });

  it('상세 창에서 중요도를 바꾸면 저장소와 함께 API를 호출한다', async () => {
    const user = userEvent.setup();
    render(<Harness initial={baseIssues} />);
    await user.click(screen.getByRole('button', { name: '이슈 a#2 상세보기' }));
    expect(screen.getByRole('dialog', { name: '이슈: a#2' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '낮음' }));
    expect(api.updatePriority).toHaveBeenCalledWith('acme/a', 2, '낮음');
    // 선택하면 창이 닫힌다
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('중요도 변경이 실패하면 원래 값으로 되돌리고 오류를 알린다', async () => {
    vi.mocked(api.updatePriority).mockRejectedValueOnce(new Error('fail'));
    const user = userEvent.setup();
    render(<Harness initial={baseIssues} />);
    await user.click(screen.getByRole('button', { name: '이슈 a#2 상세보기' }));
    await user.click(screen.getByRole('button', { name: '낮음' }));
    expect(await screen.findByText('중요도 변경에 실패했습니다. 다시 시도해주세요.')).toBeInTheDocument();
    // 되돌려졌는지 상세 창을 다시 열어 확인
    await user.click(screen.getByRole('button', { name: '이슈 a#2 상세보기' }));
    expect(screen.getByRole('button', { name: '높음' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('카드에는 단계·중요도 선택 상자가 없다', () => {
    render(<Harness initial={baseIssues} />);
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  });

  it('상세 창은 Escape로 닫힌다', async () => {
    const user = userEvent.setup();
    render(<Harness initial={baseIssues} />);
    await user.click(screen.getByRole('button', { name: '이슈 a#2 상세보기' }));
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('저장소 표시에서 acme/ 는 뺀다', () => {
    render(<Harness initial={baseIssues} />);
    expect(screen.getAllByText('a').length).toBeGreaterThan(0);
    expect(screen.queryByText('acme/a')).not.toBeInTheDocument();
  });

  it('상세 창에 단계 아래로 상세 내용을 보여 준다', async () => {
    const user = userEvent.setup();
    render(<Harness initial={baseIssues} />);
    await user.click(screen.getByRole('button', { name: '이슈 a#1 상세보기' }));
    const body = screen.getByRole('region', { name: '상세 내용' });
    expect(body).toHaveTextContent('첫 줄');
    expect(body).toHaveTextContent('둘째 줄');
  });

  it('상세 내용이 없으면 안내 문구를 보여 준다', async () => {
    const user = userEvent.setup();
    render(<Harness initial={baseIssues} />);
    await user.click(screen.getByRole('button', { name: '이슈 a#2 상세보기' }));
    expect(screen.getByRole('region', { name: '상세 내용' })).toHaveTextContent('내용이 없습니다');
  });

  it('계획 이슈 상세 창에서 다음 단계를 시작하면 토스트로 알린다', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({ comments: [], pulls: [], next_stage_ready: true });
    vi.mocked(api.startNextStage).mockResolvedValueOnce(undefined);
    const user = userEvent.setup();
    render(<Harness initial={baseIssues} />);
    await user.click(screen.getByRole('button', { name: '이슈 a#2 상세보기' }));
    await user.click(await screen.findByRole('button', { name: '다음 단계 시작' }));
    expect(api.startNextStage).toHaveBeenCalledWith('acme/a', 2);
    expect(await screen.findByText('a#2의 다음 단계를 시작했습니다.')).toBeInTheDocument();
  });

  it('카드 버튼 이름은 상세보기이다', () => {
    render(<Harness initial={baseIssues} />);
    expect(screen.getAllByRole('button', { name: /상세보기/ })[0]).toHaveTextContent('상세보기');
  });

  it('저장소가 달라 번호가 같은 이슈도 저장소#번호로 구분된다', () => {
    render(<Harness initial={baseIssues} />);
    expect(screen.getByRole('button', { name: '이슈 a#1 상세보기' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '이슈 b#1 상세보기' })).toBeInTheDocument();
    expect(screen.getByText('a#1')).toBeInTheDocument();
    expect(screen.getByText('b#1')).toBeInTheDocument();
  });

  it('토스트에도 저장소#번호가 쓰인다', async () => {
    const user = userEvent.setup();
    render(<Harness initial={baseIssues} />);
    await user.click(screen.getByRole('button', { name: '이슈 a#2 상세보기' }));
    await user.click(screen.getByRole('button', { name: '낮음' }));
    expect(await screen.findByText('a#2의 중요도를 낮음(으)로 바꿨습니다.')).toBeInTheDocument();
  });

  it('종료 칸은 저장소별로 묶여 기본으로 접혀 있고 펼치면 카드가 보인다', async () => {
    const user = userEvent.setup();
    const closed: ApiIssue[] = [
      { id: 7, title: '끝난 일', stage: 'closed', repo: 'acme/a', priority: '보통', labels: [] },
      { id: 8, title: '또 끝난 일', stage: 'closed', repo: 'acme/b', priority: '보통', labels: [] }
    ];
    render(<Harness initial={closed} />);
    const groupA = screen.getByText('a (1)').closest('details') as HTMLDetailsElement;
    const groupB = screen.getByText('b (1)').closest('details') as HTMLDetailsElement;
    expect(groupA.open).toBe(false);
    expect(groupB.open).toBe(false);
    await user.click(screen.getByText('a (1)'));
    expect(groupA.open).toBe(true);
    expect(groupB.open).toBe(false);
  });

  it('알 수 없는 단계의 이슈는 대기에, PR을 올린 qa 이슈는 QA 칸에 보인다', () => {
    render(
      <Harness
        initial={[
          { id: 9, title: '모르는 이슈', stage: 'mystery', repo: 'acme/a', priority: '보통', labels: [] },
          { id: 10, title: 'PR 올린 이슈', stage: 'qa', repo: 'acme/a', priority: '높음', labels: [] }
        ]}
      />
    );
    expect(document.querySelector('[data-stage="pending"]') as HTMLElement).toHaveTextContent('모르는 이슈');
    expect(document.querySelector('[data-stage="qa"]') as HTMLElement).toHaveTextContent('PR 올린 이슈');
    expect(document.querySelector('[data-stage="development"]') as HTMLElement).not.toHaveTextContent('PR 올린 이슈');
  });

  it('상세 창에 에이전트 PR 링크와 최근 진행 기록을 보여 준다', async () => {
    const user = userEvent.setup();
    render(<Harness initial={baseIssues} />);
    await user.click(screen.getByRole('button', { name: '이슈 a#2 상세보기' }));
    const region = await screen.findByRole('region', { name: '진행 기록' });
    expect(await within(region).findByRole('link', { name: 'PR #9' })).toHaveAttribute('href', 'https://github.com/o/r/pull/9');
    expect(within(region).getByText(/병합됨/)).toBeInTheDocument();
    expect(within(region).getByText(/PR #9을 올렸습니다/)).toBeInTheDocument();
  });

  it('대기 칸은 등록순이고 중요도 높음만 맨 위다 (보통과 낮음은 구분하지 않는다)', () => {
    const waiting: ApiIssue[] = [
      { id: 3, title: '셋째로 등록한 보통', stage: 'pending', repo: 'o/r', priority: '보통', labels: [], created_at: '2026-12-18T03:00:00Z' },
      { id: 1, title: '첫째로 등록한 낮음', stage: 'pending', repo: 'o/r', priority: '낮음', labels: [], created_at: '2026-12-18T01:00:00Z' },
      { id: 4, title: '넷째로 등록한 높음', stage: 'pending', repo: 'o/r', priority: '높음', labels: [], created_at: '2026-12-18T04:00:00Z' },
      { id: 2, title: '둘째로 등록한 보통', stage: 'pending', repo: 'o/r', priority: '보통', labels: [], created_at: '2026-12-18T02:00:00Z' }
    ];
    render(<Harness initial={waiting} />);
    const titles = screen.getAllByRole('heading', { level: 3 }).map(h => h.textContent);
    expect(titles).toEqual(['넷째로 등록한 높음', '첫째로 등록한 낮음', '둘째로 등록한 보통', '셋째로 등록한 보통']);
  });

  it('서버가 넘기지 못해 멈춘 이슈는 카드에 멈춤으로 표시한다', () => {
    render(<Harness initial={[{ id: 5, title: '리뷰 대기', stage: 'qa', repo: 'o/r', priority: '보통', labels: [], stopped: true }, baseIssues[0]]} />);
    expect(screen.getAllByText('멈춤')).toHaveLength(1);
  });

  it('카드는 끌어 옮기지 않는다', () => {
    render(<Harness initial={[baseIssues[0]]} />);
    expect(screen.queryByRole('button', { name: /낮은 일/ })).not.toBeInTheDocument();
  });

  it('칸을 접은 상태를 기억해 다음에도 접혀 있다', async () => {
    const user = userEvent.setup();
    const first = render(<Harness initial={[]} />);
    await user.click(screen.getByRole('heading', { level: 2, name: '착수' }));
    await waitFor(() => expect(localStorage.getItem('pixelcorp:open:stage:kickoff')).toBe('0'));
    first.unmount();
    render(<Harness initial={[]} />);
    expect(screen.getByRole('heading', { level: 2, name: '착수' }).closest('details')).not.toHaveAttribute('open');
  });

  it('칸 이름은 제목이라 화면 읽기 프로그램으로 칸 사이를 건너갈 수 있다', () => {
    render(<Harness initial={[]} />);
    expect(screen.getAllByRole('heading', { level: 2 }).map(h => h.textContent)).toEqual(['대기', '착수', '개발', 'QA', '종료']);
  });
});
