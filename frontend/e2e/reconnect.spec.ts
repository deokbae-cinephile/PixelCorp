import { test, expect, type Page } from '@playwright/test';

// 실시간 연결이 끊겼다 다시 붙는 흐름은 실제 브라우저에서 본다. API는 가짜로 돌려준다
const REPO = 'acme/movie';
const issue = (stage: string, stopped = false) => ({ id: 1, title: '검색', stage, repo: REPO, labels: [], priority: '보통', body: '', stopped });
const EMPTY: Record<string, unknown> = {
  '/api/kickoff/questions': { questions: [] },
  '/api/alerts': { alerts: [], push_key: 'k' },
  '/api/status': { llm: 'healthy', current: null, queued: [], deliveries: [] }
};

/** list: 지금 서버가 줄 이슈 */
async function open(page: Page, list: () => unknown[]) {
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/issues') return route.fulfill({ json: { issues: list(), repos: [REPO] } });
    return route.fulfill({ json: EMPTY[path] ?? {} });
  });
  await page.goto('/');
}

const column = (page: Page, stage: string) => page.locator(`#stage-${stage}`);

test('실시간 연결이 끊긴 동안 바뀐 단계와 질문을 다시 연결되면 읽어 온다', async ({ page }) => {
  let stage = 'kickoff';
  const sockets: Array<{ close: () => unknown }> = [];
  await page.routeWebSocket(/\/ws$/, ws => { sockets.push(ws); });
  await open(page, () => [issue(stage)]);
  await expect(column(page, 'kickoff').getByText('검색')).toBeVisible();
  const question = { question: '색은?', options: ['초록', '파랑'], recommended: 0 };
  await page.route('**/api/kickoff/questions', route => route.fulfill({ json: { questions: [{ repo: REPO, issue_number: 1, questions: [question] }] } }));
  stage = 'qa';
  await sockets.at(-1)?.close();
  await expect(column(page, 'qa').getByText('검색')).toBeVisible();
  await expect(page.getByRole('group', { name: '1. 색은?' })).toBeVisible();
});
