import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { IssueDetailModal } from '../components/IssueDetailModal';
import { api } from '../services/api';

vi.mock('../services/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../services/api')>();
  return {
    ...actual,
    api: {
      getIssueActivity: vi.fn().mockResolvedValue({
        comments: [
          {
            user: 'deokbae-cinephile',
            body: '<!-- x -->\n## 🎨 디자인 문서\n\n아주 긴 본문 내용',
            created_at: '2026-12-15T11:08:58+00:00',
            url: 'https://github.com/o/r/issues/7#issuecomment-1'
          }
        ],
        pulls: []
      })
    }
  };
});

describe('IssueDetailModal 진행 기록', () => {
  it('코멘트는 첫 줄과 GitHub 링크만 보이고 본문·표식은 숨긴다', async () => {
    render(
      <IssueDetailModal
        issue={{ id: 7, title: '스타일 기반', stage: 'kickoff', repo: 'o/r', priority: '보통', labels: [], body: '<!-- plan-item: parent=1 order=1 -->\n작업 설명' }}
        stageName="착수"
        onClose={vi.fn()}
        onPriorityChange={vi.fn()}
      />
    );
    expect(await screen.findByText('🎨 디자인 문서')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /GitHub에서 보기/ })).toHaveAttribute('href', 'https://github.com/o/r/issues/7#issuecomment-1');
    expect(screen.queryByText(/아주 긴 본문 내용/)).not.toBeInTheDocument();
    // 상세 내용도 숨은 표식 없이 보인다
    expect(screen.getByRole('region', { name: '상세 내용' })).toHaveTextContent(/^작업 설명$/);
    // 시각은 한국 시간
    expect(screen.getByText(/2026-12-15 20:08/)).toBeInTheDocument();
  });
});

describe('IssueDetailModal 소요 시간과 멈춤', () => {
  const closed = { id: 9, title: '검색', stage: 'closed', repo: 'o/r', priority: '보통' as const, labels: [], body: '' };

  it('종료한 이슈는 종료까지 걸린 시간을 전체와 단계별로 보여 준다 (0초인 구간은 뺀다)', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({
      comments: [],
      pulls: [],
      timeline: { total_seconds: 3900, closed: true, stages: { pending: 120, kickoff: 180, waiting: 0, development: 600, qa: 3000 } }
    });
    render(<IssueDetailModal issue={closed} stageName="종료" onClose={vi.fn()} onPriorityChange={vi.fn()} />);
    const duration = await screen.findByRole('group', { name: '소요 시간' });
    expect(duration).toHaveTextContent('종료까지 1시간 5분');
    expect(within(duration).getByText('착수').nextElementSibling).toHaveTextContent('3분');
    expect(within(duration).getByText('개발').nextElementSibling).toHaveTextContent('10분');
    expect(within(duration).getByText('QA').nextElementSibling).toHaveTextContent('50분');
    expect(within(duration).queryByText('답 대기')).not.toBeInTheDocument();
  });

  it('진행 중인 이슈는 지금까지의 경과와 답을 기다린 시간을 따로 보여 준다', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({
      comments: [],
      pulls: [],
      timeline: { total_seconds: 1900, closed: false, stages: { pending: 60, kickoff: 40, waiting: 1800 } }
    });
    render(<IssueDetailModal issue={{ ...closed, stage: 'kickoff' }} stageName="착수" onClose={vi.fn()} onPriorityChange={vi.fn()} />);
    const duration = await screen.findByRole('group', { name: '소요 시간' });
    expect(duration).toHaveTextContent('지금까지 31분 40초');
    expect(within(duration).getByText('답 대기').nextElementSibling).toHaveTextContent('30분');
  });

  it('멈춘 이슈는 멈춤 표시와 서버가 남긴 사유를 보여 준다', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({
      comments: [{ user: 'bot', body: '## ⚠️ QA를 멈췄어요\n\nCodeRabbit 리뷰가 오지 않았어요', created_at: '2026-12-18T01:00:00+00:00' }],
      pulls: []
    });
    const onResume = vi.fn();
    const issue = { ...closed, stage: 'qa', stopped: true };
    render(<IssueDetailModal issue={issue} stageName="QA" onClose={vi.fn()} onPriorityChange={vi.fn()} onResume={onResume} />);
    expect(await screen.findByText(/⚠️ QA를 멈췄어요 아래 진행 기록을 확인한 뒤 다시 진행을 누르면 이 단계부터 이어 갑니다/)).toBeInTheDocument();
    expect(screen.getByText('멈춤')).toBeInTheDocument();
    // 같은 칸에는 끌어 놓을 수 없어 버튼으로 다시 진행한다 (test-4: 대기로 갔다가 QA로 두 번 옮겨야 했다)
    await userEvent.setup().click(screen.getByRole('button', { name: '다시 진행' }));
    expect(onResume).toHaveBeenCalledWith(issue);
  });

  it('맨 아래 가로 전체 닫기 버튼으로도 닫힌다 (스크롤하면 위쪽 X가 멀어서)', async () => {
    const onClose = vi.fn();
    render(<IssueDetailModal issue={{ ...closed, stage: 'qa' }} stageName="QA" onClose={onClose} onPriorityChange={vi.fn()} />);
    const buttons = await screen.findAllByRole('button', { name: '닫기' });
    // 위쪽 X 아이콘과 맨 아래 버튼 두 개다
    expect(buttons).toHaveLength(2);
    await userEvent.setup().click(buttons[1]);
    expect(onClose).toHaveBeenCalled();
  });
});

describe('IssueDetailModal 다음 단계 시작', () => {
  const plan = { id: 5, title: '[프로젝트 설정] 준비와 계획', stage: 'closed', repo: 'o/r', priority: '보통' as const, labels: [], body: '' };

  it('손으로 종료해 멈춘 계획 이슈는 다음 단계 시작 버튼을 보이고, 누르는 동안 비활성이며 시작하면 감춘다', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({ comments: [], pulls: [], next_stage_ready: true });
    let finish: (ok: boolean) => void = () => {};
    const onStartNextStage = vi.fn(() => new Promise<boolean>(resolve => (finish = resolve)));
    render(<IssueDetailModal issue={plan} stageName="종료" onClose={vi.fn()} onPriorityChange={vi.fn()} onStartNextStage={onStartNextStage} />);
    const button = await screen.findByRole('button', { name: '다음 단계 시작' });
    await userEvent.setup().click(button);
    expect(onStartNextStage).toHaveBeenCalledWith(plan);
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('aria-busy', 'true');
    finish(true);
    await waitFor(() => expect(screen.queryByRole('button', { name: '다음 단계 시작' })).not.toBeInTheDocument());
  });

  it('시작하지 못하면 버튼을 다시 누를 수 있다', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({ comments: [], pulls: [], next_stage_ready: true });
    render(<IssueDetailModal issue={plan} stageName="종료" onClose={vi.fn()} onPriorityChange={vi.fn()} onStartNextStage={vi.fn().mockResolvedValue(false)} />);
    const button = await screen.findByRole('button', { name: '다음 단계 시작' });
    await userEvent.setup().click(button);
    await waitFor(() => expect(button).toBeEnabled());
    expect(button).toHaveAttribute('aria-busy', 'false');
  });

  it('멈춘 단계가 없으면 버튼을 보이지 않는다', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({ comments: [], pulls: [], next_stage_ready: false });
    render(<IssueDetailModal issue={plan} stageName="종료" onClose={vi.fn()} onPriorityChange={vi.fn()} onStartNextStage={vi.fn()} />);
    await screen.findByText('코멘트가 없습니다.');
    expect(screen.queryByRole('button', { name: '다음 단계 시작' })).not.toBeInTheDocument();
  });
});

describe('IssueDetailModal 디자인 QA', () => {
  const issue = { id: 12, title: '메인: 헤더·배너', stage: 'qa', repo: 'o/r', priority: '보통' as const, labels: [], body: '' };

  it('디자인 QA 점수·차이·레퍼런스와 완성 캡처를 나란히 보여 주고, 없앤 기획서·디자인 명세 칸은 없다', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({
      comments: [],
      pulls: [],
      design_qa: {
        score: 63,
        pass_score: 70,
        diffs: ['헤더: 레퍼런스는 높이 74px 헤더가 있는데 지금은 없음'],
        target: 'pc',
        images: {
          'reference-desktop': '/api/design-qa/o/r/12/reference-desktop.png',
          'app-desktop': '/api/design-qa/o/r/12/app-desktop.png',
          'app-mobile': '/api/design-qa/o/r/12/app-mobile.png'
        }
      }
    });
    render(<IssueDetailModal issue={issue} stageName="QA" onClose={vi.fn()} onPriorityChange={vi.fn()} />);
    const qa = await screen.findByRole('region', { name: '디자인 QA' });
    expect(screen.queryByRole('region', { name: '기획서' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: '디자인 명세' })).not.toBeInTheDocument();
    expect(qa).toHaveTextContent('63점');
    expect(qa).toHaveTextContent('기준 70점');
    expect(within(qa).getByText(/헤더: 레퍼런스는 높이 74px/)).toBeInTheDocument();
    expect(within(qa).getByRole('img', { name: '레퍼런스 첫 화면 (PC)' })).toHaveAttribute('src', '/api/design-qa/o/r/12/reference-desktop.png');
    expect(within(qa).getByRole('img', { name: '완성 화면 (PC)' })).toBeInTheDocument();
    // PC Only면 모바일 캡처는 보이지 않는다
    expect(within(qa).queryByRole('img', { name: '완성 화면 (모바일)' })).not.toBeInTheDocument();
  });

  it('디자인 QA가 없으면 그 칸을 보이지 않는다', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({ comments: [], pulls: [] });
    render(<IssueDetailModal issue={issue} stageName="QA" onClose={vi.fn()} onPriorityChange={vi.fn()} />);
    await screen.findByText('코멘트가 없습니다.');
    expect(screen.queryByRole('region', { name: '디자인 QA' })).not.toBeInTheDocument();
  });
});

describe('IssueDetailModal 열어 둔 채 바뀌는 내용', () => {
  const issue = { id: 20, title: '`Button` 고치기', stage: 'development', repo: 'o/r', priority: '보통' as const, labels: [], body: '' };
  const props = { stageName: '개발', onClose: vi.fn(), onPriorityChange: vi.fn() };
  const stopComment = { user: 'bot', body: '## ⚠️ PR 감시를 멈췄어요', created_at: '2026-12-18T01:00:00+00:00' };

  it('제목의 백틱은 보이지 않는다', async () => {
    render(<IssueDetailModal issue={issue} {...props} />);
    expect(await screen.findByText('Button 고치기')).toBeInTheDocument();
  });

  it('이 이슈의 단계·멈춤이 바뀌거나 실시간 알림이 오면 진행 기록을 다시 읽는다', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({ comments: [], pulls: [] });
    const { rerender } = render(<IssueDetailModal issue={issue} {...props} />);
    await screen.findByText('코멘트가 없습니다.');
    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({ comments: [stopComment], pulls: [] });
    rerender(<IssueDetailModal issue={{ ...issue, stage: 'qa', stopped: true }} {...props} />);
    expect(await screen.findByText(/⚠️ PR 감시를 멈췄어요 아래 진행 기록을/)).toBeInTheDocument();

    vi.mocked(api.getIssueActivity).mockResolvedValueOnce({ comments: [stopComment], pulls: [{ number: 9, url: 'https://github.com/o/r/pull/9', state: 'open' }] });
    act(() => { window.dispatchEvent(new CustomEvent('ws-message', { detail: { type: 'delivery_update', issue: 20, repo: 'o/r' } })); });
    expect(await screen.findByRole('link', { name: 'PR #9' })).toBeInTheDocument();
  });

  it('다른 이슈의 알림에는 다시 읽지 않는다', async () => {
    render(<IssueDetailModal issue={issue} {...props} />);
    await screen.findByText('🎨 디자인 문서');
    vi.mocked(api.getIssueActivity).mockClear();
    act(() => { window.dispatchEvent(new CustomEvent('ws-message', { detail: { type: 'delivery_update', issue: 21, repo: 'o/r' } })); });
    expect(api.getIssueActivity).not.toHaveBeenCalled();
  });

  it('다시 진행을 눌러 버튼이 사라져도 초점은 창 안에 남는다', async () => {
    const stopped = { ...issue, stopped: true };
    const { rerender } = render(<IssueDetailModal issue={stopped} {...props} onResume={vi.fn()} />);
    await userEvent.setup().click(screen.getByRole('button', { name: '다시 진행' }));
    rerender(<IssueDetailModal issue={{ ...stopped, stopped: false }} {...props} onResume={vi.fn()} />);
    expect(document.activeElement?.closest('[role="dialog"]')).not.toBeNull();
    await screen.findByText('🎨 디자인 문서');
  });

  it('다음 단계를 시작한 뒤 그 단계도 멈추면, 창을 다시 열었을 때 버튼이 또 보인다', async () => {
    vi.mocked(api.getIssueActivity).mockResolvedValue({ comments: [], pulls: [], next_stage_ready: true });
    const start = vi.fn().mockResolvedValue(true);
    const { rerender } = render(<IssueDetailModal issue={issue} {...props} onStartNextStage={start} />);
    await userEvent.setup().click(await screen.findByRole('button', { name: '다음 단계 시작' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: '다음 단계 시작' })).not.toBeInTheDocument());
    rerender(<IssueDetailModal issue={null} {...props} onStartNextStage={start} />);
    rerender(<IssueDetailModal issue={issue} {...props} onStartNextStage={start} />);
    expect(await screen.findByRole('button', { name: '다음 단계 시작' })).toBeInTheDocument();
  });

  it('같은 초에 달린 코멘트나 같은 차이 문구가 있어도 모두 보인다 (키 중복 경고 없음)', async () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.mocked(api.getIssueActivity).mockResolvedValue({
      comments: [stopComment, { ...stopComment, body: '둘째 코멘트' }], pulls: [],
      design_qa: { score: 80, pass_score: 90, diffs: ['간격 차이', '간격 차이'], images: {} }
    });
    render(<IssueDetailModal issue={issue} {...props} />);
    expect(await screen.findAllByText('간격 차이')).toHaveLength(2);
    expect(screen.getByText('둘째 코멘트')).toBeInTheDocument();
    expect(errors).not.toHaveBeenCalled();
    errors.mockRestore();
  });
});
