import { describe, it, expect, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { render, screen, within } from '@testing-library/react';
import { AgentSummary } from '../components/AgentSummary';
import type { ApiIssue } from '../services/api';

const issue = (id: number, stage: string): ApiIssue => ({ id, title: `t${id}`, stage, repo: 'o/r', labels: [], priority: '보통' });

describe('AgentSummary (현황판)', () => {
  it('대기 · 착수 · 개발 · QA · 종료 다섯 칸이고 숫자만 보여 주며 0건은 -로 표시한다', () => {
    render(<AgentSummary issues={[]} onSelect={vi.fn()} />);
    const board = screen.getByRole('region', { name: '현황판' });
    for (const name of ['대기', '착수', '개발', 'QA', '종료']) {
      const button = within(board).getByRole('button', { name: `${name} 0, 보드의 ${name} 칸으로 이동` });
      expect(within(button).getByText('-')).toBeInTheDocument();
    }
    // 없앤 단계는 칸이 없다
    expect(within(board).queryByRole('button', { name: /^(기획|디자인) / })).not.toBeInTheDocument();
  });

  it('QA 이슈는 개발과 따로 QA 칸에 센다', () => {
    render(
      <AgentSummary
        issues={[issue(1, 'pending'), issue(2, 'kickoff'), issue(3, 'development'), issue(4, 'development'), issue(5, 'qa'), issue(6, 'closed')]}
        onSelect={vi.fn()}
      />
    );
    const board = screen.getByRole('region', { name: '현황판' });
    expect(within(board).getByRole('button', { name: /^착수 1,/ })).toBeInTheDocument();
    expect(within(board).getByRole('button', { name: /^개발 2,/ })).toBeInTheDocument();
    expect(within(board).getByRole('button', { name: /^QA 1,/ })).toBeInTheDocument();
  });

  it('칸을 누르면 보드의 같은 단계 칸으로 이동한다', async () => {
    const onSelect = vi.fn();
    render(<AgentSummary issues={[issue(1, 'pending')]} onSelect={onSelect} />);
    await userEvent.click(screen.getByRole('button', { name: /^QA 0,/ }));
    expect(onSelect).toHaveBeenCalledWith('stage-qa');
    await userEvent.click(screen.getByRole('button', { name: /^대기 1,/ }));
    expect(onSelect).toHaveBeenLastCalledWith('stage-pending');
  });
});
