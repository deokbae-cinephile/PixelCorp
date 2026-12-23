import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { NowWorking } from '../components/NowWorking';
import { api } from '../services/api';

vi.mock('../services/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../services/api')>();
  return {
    ...actual,
    api: {
      getStatus: vi.fn().mockResolvedValue({
        llm: 'healthy',
        current: { repo: 'deokbae-cinephile/CineHouse', issue: 11, stage: 'development', started_at: 0 },
        queued: [],
        deliveries: [],
        fixing: []
      })
    }
  };
});

describe('NowWorking', () => {
  it('지금 하는 일을 한 줄로 보이고, 누르면 그 이슈로 이동한다', async () => {
    const onOpenIssue = vi.fn();
    render(<NowWorking onOpenIssue={onOpenIssue} />);
    await userEvent.click(await screen.findByRole('button', { name: '지금은 개발자가 CineHouse#11을 작업 중입니다.' }));
    expect(onOpenIssue).toHaveBeenCalledWith('deokbae-cinephile/CineHouse', 11);
  });

  it('서버가 응답하지 않으면 지난 상태를 남기지 않고 읽지 못했다고 알린다', async () => {
    render(<NowWorking onOpenIssue={vi.fn()} />);
    await screen.findByRole('button', { name: /작업 중입니다/ });
    vi.mocked(api.getStatus).mockRejectedValueOnce(new Error('502'));
    act(() => { window.dispatchEvent(new CustomEvent('ws-message', { detail: { type: 'refresh' } })); });
    expect(await screen.findByText('서버 상태를 불러오지 못했습니다.')).toBeInTheDocument();
    expect(screen.queryByText(/작업 중입니다/)).not.toBeInTheDocument();
  });
});
