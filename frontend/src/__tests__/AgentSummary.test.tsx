import { describe, it, expect, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { render, screen, within } from '@testing-library/react';
import { AgentSummary } from '../components/AgentSummary';
import type { ApiIssue } from '../services/api';

const issue = (id: number, stage: string): ApiIssue => ({ id, title: `t${id}`, stage, repo: 'o/r', labels: [], priority: '보통' });

describe('AgentSummary (현황판)', () => {
  it('대기 · 기획 · 디자인 · 개발 · 종료 다섯 칸이고 숫자만 보여 주며 0건은 -로 표시한다', () => {
    render(<AgentSummary issues={[]} onSelect={vi.fn()} />);
    const board = screen.getByRole('region', { name: '현황판' });
    for (const name of ['대기', '기획', '디자인', '개발', '종료']) {
      expect(within(board).getByRole('button', { name: new RegExp(`^${name} 0건`) })).toHaveTextContent(`${name}-`);
    }
    expect(within(board).queryByText('QA')).not.toBeInTheDocument();
  });

  it('PR 감시 중(qa)인 이슈는 개발 칸에 센다', () => {
    render(
      <AgentSummary
        issues={[issue(1, 'pending'), issue(2, 'kickoff'), issue(3, 'design'), issue(4, 'development'), issue(5, 'qa'), issue(6, 'closed')]}
        onSelect={vi.fn()}
      />
    );
    const board = screen.getByRole('region', { name: '현황판' });
    expect(within(board).getByRole('button', { name: /^기획 1건/ })).toBeInTheDocument();
    expect(within(board).getByRole('button', { name: /^디자인 1건/ })).toBeInTheDocument();
    expect(within(board).getByRole('button', { name: /^개발 2건/ })).toBeInTheDocument();
  });

  it('칸을 누르면 보드의 같은 단계 칸으로 이동한다', async () => {
    const onSelect = vi.fn();
    render(<AgentSummary issues={[issue(1, 'pending')]} onSelect={onSelect} />);
    await userEvent.click(screen.getByRole('button', { name: /^디자인 0건/ }));
    expect(onSelect).toHaveBeenCalledWith('stage-design');
    await userEvent.click(screen.getByRole('button', { name: /^대기 1건/ }));
    expect(onSelect).toHaveBeenLastCalledWith('stage-pending');
  });
});
