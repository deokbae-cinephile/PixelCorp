import { describe, it, expect, vi } from 'vitest';
import { render } from '@testing-library/react';
import { axe } from 'vitest-axe';

// 백엔드 API 클라이언트 목킹 (접근성 검사 시 실제 네트워크 호출 방지)
vi.mock('../../services/api', () => ({
  PRIORITIES: ['높음', '보통', '낮음'],
  // 보관한 이슈 목록이 없는 첫 방문 상태로 둔다
  issueCache: { read: () => null, write: vi.fn() },
  api: {
    getIssues: vi.fn().mockResolvedValue({ issues: [], failedRepos: [] }),
    getStatus: vi.fn().mockResolvedValue({ llm: 'healthy', current: null, queued: [], deliveries: [] }),
    getAlerts: vi.fn().mockResolvedValue({ alerts: [], pushKey: 'k' }),
    getSettings: vi.fn().mockResolvedValue({
      roles: { developer: { model: 'q', preset: 'p' } },
      models: ['q'], presets: ['p'], defaults: { model: 'q', preset: 'p' }
    }),
    getKickoffQuestions: vi.fn().mockResolvedValue([]),
    getRepos: vi.fn().mockResolvedValue([]),
    createIssue: vi.fn(),
    updateStage: vi.fn()
  }
}));

import App from '../../App';

describe('접근성 테스트', () => {
  it('App 컴포넌트에 접근성 위반이 없어야 한다', async () => {
    const { container } = render(<App />);
    const results = await axe(container);
    expect(results.violations).toHaveLength(0);
  });

  it('모든 버튼에 aria-label 또는 텍스트가 있어야 한다', () => {
    const { container } = render(<App />);
    const buttons = container.querySelectorAll('button');

    buttons.forEach((button) => {
      const hasText = button.textContent?.trim();
      const hasAriaLabel = button.getAttribute('aria-label');
      expect(hasText || hasAriaLabel).toBeTruthy();
    });
  });

  it('입력 필드에 레이블이 있어야 한다', () => {
    const { container } = render(<App />);
    const inputs = container.querySelectorAll('input, textarea, select');

    inputs.forEach((input) => {
      const id = input.getAttribute('id');
      const hasAriaLabel = input.getAttribute('aria-label');
      const hasAriaLabelledby = input.getAttribute('aria-labelledby');

      const hasLabel =
        (id && container.querySelector(`label[for="${id}"]`)) ||
        hasAriaLabel ||
        hasAriaLabelledby;

      expect(hasLabel).toBeTruthy();
    });
  });
});
