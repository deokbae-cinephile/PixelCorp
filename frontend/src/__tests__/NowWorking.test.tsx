import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { NowWorking } from '../components/NowWorking';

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
});
