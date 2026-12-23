import { test, expect, type Page } from '@playwright/test';

// 카드 옮기기(끌기)는 실제 브라우저에서만 확인할 수 있어 여기서 본다. API는 가짜로 돌려준다
const REPO = 'deokbae-cinephile/movie';
const issue = (stage: string, stopped = false) => ({ id: 1, title: '검색', stage, repo: REPO, labels: [], priority: '보통', body: '', stopped });
const EMPTY: Record<string, unknown> = {
  '/api/kickoff/questions': { questions: [] },
  '/api/status': { llm: 'healthy', current: null, queued: [], deliveries: [] },
  '/api/repo-health': { checked_at: '', repos: [] }
};

/** list: 지금 서버가 줄 이슈, onMove: 단계 변경 요청에 줄 응답 */
async function open(page: Page, list: () => unknown[], onMove: (stage: string) => Promise<{ status: number; json: unknown }>) {
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/update-stage') return route.fulfill(await onMove(route.request().postDataJSON().stage));
    if (path === '/api/issues') return route.fulfill({ json: { issues: list(), repos: [REPO] } });
    return route.fulfill({ json: EMPTY[path] ?? {} });
  });
  await page.goto('/');
}

const column = (page: Page, stage: string) => page.locator(`#stage-${stage}`);
const handle = (page: Page) => page.getByRole('button', { name: /movie#1.*검색/ }).first();

/** 스페이스로 잡고 오른쪽 화살표를 눌러 그 칸에 놓는다. 누른 횟수를 돌려준다 */
async function moveByKeyboard(page: Page, stage: string) {
  await handle(page).focus();
  await page.keyboard.press('Space');
  let presses = 0;
  while (presses < 60 && !(await column(page, stage).evaluate(el => el.classList.contains('border-crt-fg')))) {
    await page.keyboard.press('ArrowRight');
    presses += 1;
    await page.waitForTimeout(60);
  }
  await page.keyboard.press('Space');
  return presses;
}

test('키보드로 몇 번만 눌러 옆 칸으로 옮기고, 결과를 한국어로 읽어 준다', async ({ page }) => {
  let stage = 'pending';
  await open(page, () => [issue(stage)], async next => {
    stage = next;
    return { status: 200, json: {} };
  });
  const presses = await moveByKeyboard(page, 'kickoff');
  expect(presses).toBeLessThanOrEqual(4);
  await expect(column(page, 'kickoff').getByText('검색')).toBeVisible();
  await expect(page.getByText('movie#1을(를) 착수 칸에 놓았습니다.')).toBeAttached();
  await expect(page.getByText(/draggable/i)).toHaveCount(0);
});

test('멈춘 카드를 옮기면 멈춤 표시가 바로 사라진다', async ({ page }) => {
  await open(page, () => [issue('kickoff', true)], () => new Promise(() => {}));
  await expect(column(page, 'kickoff').getByText('멈춤')).toBeVisible();
  await moveByKeyboard(page, 'development');
  await expect(column(page, 'development').getByText('검색')).toBeVisible();
  await expect(page.getByText('멈춤')).toHaveCount(0);
});

test('서버가 옮긴 뒤 실패를 알리면 사유를 보이고 서버의 단계로 맞춘다', async ({ page }) => {
  let stage = 'kickoff';
  await open(page, () => [issue(stage)], async next => {
    stage = next;
    return { status: 502, json: { detail: '단계는 옮겼지만 다시 진행 표시를 남기지 못했어요' } };
  });
  await moveByKeyboard(page, 'development');
  await expect(page.getByText('단계는 옮겼지만 다시 진행 표시를 남기지 못했어요')).toBeVisible();
  await expect(column(page, 'development').getByText('검색')).toBeVisible();
});

test('빠르게 두 번 옮긴 뒤 앞 요청이 늦게 실패해도 뒤 이동은 그대로다', async ({ page }) => {
  let stage = 'pending';
  let failFirst = () => {};
  await open(page, () => [issue(stage)], next => {
    if (next === 'kickoff') return new Promise(resolve => { failFirst = () => resolve({ status: 500, json: {} }); });
    stage = next;
    return Promise.resolve({ status: 200, json: {} });
  });
  await moveByKeyboard(page, 'kickoff');
  await expect(column(page, 'kickoff').getByText('검색')).toBeVisible();
  // 놓는 움직임이 끝난 뒤에 다시 잡는다
  await page.waitForTimeout(400);
  await moveByKeyboard(page, 'development');
  await expect(column(page, 'development').getByText('검색')).toBeVisible();
  failFirst();
  await page.waitForTimeout(800);
  await expect(column(page, 'development').getByText('검색')).toBeVisible();
  await expect(column(page, 'pending').getByText('검색')).toHaveCount(0);
});

test('휴대폰에서 실패 안내가 잘리지 않는다', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, () => [issue('kickoff', true)], async () => ({ status: 502, json: { detail: '단계는 옮겼지만 다시 진행 표시를 남기지 못해 이어 가지 않았어요. 다시 옮겨 주세요' } }));
  await page.getByRole('button', { name: '이슈 movie#1 상세보기' }).click();
  await page.getByRole('button', { name: '다시 진행' }).click();
  const text = page.getByText(/단계는 옮겼지만/);
  await expect(text).toBeVisible();
  expect(await text.evaluate(el => el.scrollHeight - el.clientHeight)).toBeLessThanOrEqual(1);
});

test('실시간 연결이 끊긴 동안 바뀐 단계와 질문을 다시 연결되면 읽어 온다', async ({ page }) => {
  let stage = 'kickoff';
  const sockets: Array<{ close: () => unknown }> = [];
  await page.routeWebSocket(/\/ws$/, ws => { sockets.push(ws); });
  await open(page, () => [issue(stage)], async () => ({ status: 200, json: {} }));
  await expect(column(page, 'kickoff').getByText('검색')).toBeVisible();
  const question = { question: '색은?', options: ['초록', '파랑'], recommended: 0 };
  await page.route('**/api/kickoff/questions', route => route.fulfill({ json: { questions: [{ repo: REPO, issue_number: 1, questions: [question] }] } }));
  stage = 'qa';
  await sockets.at(-1)?.close();
  await expect(column(page, 'qa').getByText('검색')).toBeVisible();
  await expect(page.getByRole('group', { name: '1. 색은?' })).toBeVisible();
});
