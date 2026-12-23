import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { KickoffPanel } from '../components/KickoffPanel';
import { api, type PendingQuestion } from '../services/api';

vi.mock('../services/api', () => ({
  api: {
    getKickoffQuestions: vi.fn(),
    answerKickoff: vi.fn().mockResolvedValue(undefined)
  }
}));

const item: PendingQuestion = {
  repo: 'deokbae-cinephile/CineHouse',
  issue_number: 12,
  requested_at: '2026-12-18T01:00:00Z',
  questions: [
    { question: '목록을 어떻게 나눌까요?', options: ['페이지 번호', '더 보기 버튼'], recommended: 1 },
    { question: '빈 결과일 때 무엇을 보일까요?', options: ['안내 문구만', '추천 검색어'], recommended: 0 }
  ]
};

describe('KickoffPanel (착수 질문)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getKickoffQuestions).mockResolvedValue([item]);
  });

  it('기다리는 질문이 없으면 패널을 보이지 않는다', async () => {
    vi.mocked(api.getKickoffQuestions).mockResolvedValue([]);
    render(<KickoffPanel onOpenIssue={vi.fn()} />);
    await waitFor(() => expect(api.getKickoffQuestions).toHaveBeenCalled());
    expect(screen.queryByRole('region', { name: '착수 질문' })).not.toBeInTheDocument();
  });

  it('질문마다 보기를 라디오로 보여 주고 개발자 추천을 미리 골라 둔다', async () => {
    render(<KickoffPanel onOpenIssue={vi.fn()} />);
    const first = await screen.findByRole('group', { name: '1. 목록을 어떻게 나눌까요?' });
    expect(within(first).getByRole('radio', { name: /더 보기 버튼/ })).toBeChecked();
    expect(within(first).getByRole('radio', { name: /페이지 번호/ })).not.toBeChecked();
    // 추천 표시는 추천 보기에만 붙는다
    expect(within(first).getAllByText('추천')).toHaveLength(1);
    expect(screen.getByRole('heading', { name: '착수 질문 (1)' })).toBeInTheDocument();
  });

  it('보기를 고르고 보내면 질문 순서대로 고른 답을 보낸다 (고르지 않은 질문은 추천대로)', async () => {
    const user = userEvent.setup();
    render(<KickoffPanel onOpenIssue={vi.fn()} />);
    const second = await screen.findByRole('group', { name: '2. 빈 결과일 때 무엇을 보일까요?' });
    await user.click(within(second).getByRole('radio', { name: /추천 검색어/ }));
    vi.mocked(api.getKickoffQuestions).mockResolvedValue([]);
    await user.click(screen.getByRole('button', { name: '답변 보내기' }));
    expect(api.answerKickoff).toHaveBeenCalledWith('deokbae-cinephile/CineHouse', 12, ['더 보기 버튼', '추천 검색어']);
    expect(await screen.findByRole('status')).toHaveTextContent('CineHouse#12에 답했습니다');
    // 남은 질문이 없으면 개수는 0 대신 - 로 보인다 (현황판과 같게)
    expect(screen.getByRole('heading', { name: '착수 질문 (-)' })).toBeInTheDocument();
  });

  it('보기에 없는 답은 직접 입력으로 적어 보낸다', async () => {
    const user = userEvent.setup();
    render(<KickoffPanel onOpenIssue={vi.fn()} />);
    await user.type(await screen.findByRole('textbox', { name: '목록을 어떻게 나눌까요? 직접 입력' }), '무한 스크롤');
    await user.click(screen.getByRole('button', { name: '답변 보내기' }));
    expect(api.answerKickoff).toHaveBeenCalledWith('deokbae-cinephile/CineHouse', 12, ['무한 스크롤', '안내 문구만']);
  });

  it('직접 입력을 골라 놓고 비워 두면 보내지 않고 그 칸에 오류를 알린다', async () => {
    const user = userEvent.setup();
    render(<KickoffPanel onOpenIssue={vi.fn()} />);
    const first = await screen.findByRole('group', { name: '1. 목록을 어떻게 나눌까요?' });
    await user.click(within(first).getByRole('radio', { name: /직접 입력/ }));
    await user.click(screen.getByRole('button', { name: '답변 보내기' }));
    expect(api.answerKickoff).not.toHaveBeenCalled();
    const field = screen.getByRole('textbox', { name: '목록을 어떻게 나눌까요? 직접 입력' });
    expect(field).toHaveAttribute('aria-invalid', 'true');
    expect(field).toHaveFocus();
    expect(screen.getByRole('alert')).toHaveTextContent('직접 입력한 답이 비어 있습니다');
  });

  it('보내는 중에는 버튼을 막아 두 번 보내지 않는다', async () => {
    const user = userEvent.setup();
    let finish = () => {};
    vi.mocked(api.answerKickoff).mockImplementationOnce(() => new Promise<void>(resolve => { finish = resolve; }));
    render(<KickoffPanel onOpenIssue={vi.fn()} />);
    await user.click(await screen.findByRole('button', { name: '답변 보내기' }));
    expect(screen.getByRole('button', { name: '보내는 중...' })).toBeDisabled();
    finish();
    await waitFor(() => expect(api.answerKickoff).toHaveBeenCalledTimes(1));
  });

  it('이슈 이름을 누르면 보드의 그 카드로 이동을 요청한다', async () => {
    const onOpenIssue = vi.fn();
    render(<KickoffPanel onOpenIssue={onOpenIssue} />);
    await userEvent.click(await screen.findByRole('button', { name: '이슈 CineHouse#12' }));
    expect(onOpenIssue).toHaveBeenCalledWith('deokbae-cinephile/CineHouse', 12);
  });
});

describe('KickoffPanel 다시 읽기와 안내', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getKickoffQuestions).mockResolvedValue([item]);
  });

  it('다른 화면에서 이미 답한 질문이면 목록을 다시 읽어 거두고 그렇다고 알린다', async () => {
    vi.spyOn(console, 'error').mockImplementationOnce(() => {});
    vi.mocked(api.answerKickoff).mockRejectedValueOnce(new Error('409'));
    render(<KickoffPanel onOpenIssue={vi.fn()} />);
    const send = await screen.findByRole('button', { name: '답변 보내기' });
    vi.mocked(api.getKickoffQuestions).mockResolvedValue([]);
    await userEvent.click(send);
    expect(await screen.findByRole('status')).toHaveTextContent('CineHouse#12의 질문은 이미 답했거나 거둔 질문입니다');
    expect(screen.queryByRole('radio')).not.toBeInTheDocument();
  });

  it('답을 보내지 못했고 질문이 남아 있으면 다시 시도하라고 알린다', async () => {
    vi.spyOn(console, 'error').mockImplementationOnce(() => {});
    vi.mocked(api.answerKickoff).mockRejectedValueOnce(new Error('502'));
    render(<KickoffPanel onOpenIssue={vi.fn()} />);
    await userEvent.click(await screen.findByRole('button', { name: '답변 보내기' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('답을 보내지 못했습니다');
    expect(screen.getByRole('button', { name: '답변 보내기' })).toBeEnabled();
  });

  it('답한 뒤 안내는 잠깐만 보이고, 기다리는 질문이 없으면 패널이 사라진다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      render(<KickoffPanel onOpenIssue={vi.fn()} />);
      const send = await screen.findByRole('button', { name: '답변 보내기' });
      vi.mocked(api.getKickoffQuestions).mockResolvedValue([]);
      await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(send);
      expect(await screen.findByRole('status')).toHaveTextContent('답했습니다');
      await act(() => vi.advanceTimersByTimeAsync(6000));
      expect(screen.queryByRole('region', { name: '착수 질문' })).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});
