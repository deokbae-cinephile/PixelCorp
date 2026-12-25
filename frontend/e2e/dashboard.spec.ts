import { test, expect, type Page } from '@playwright/test';
import { appName } from '../appName.ts';

// 화면 흐름만 검사하도록 API 응답을 가짜로 돌려준다 (실제 서버·GitHub에 접속하지 않는다)
const ISSUES = [
  { id: 1, title: '프로젝트 시작', stage: 'development', repo: 'acme/movie', labels: [], priority: '높음', body: '첫 이슈' },
  { id: 2, title: '문서 정리', stage: 'closed', repo: 'acme/movie', labels: [], priority: '보통', body: '' }
];

async function mockApi(page: Page) {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url());
    const json = (body: unknown) => route.fulfill({ json: body });
    switch (url.pathname) {
      case '/api/kickoff/questions':
        return json({ questions: [] });
      case '/api/status':
        return json({ llm: 'healthy', current: null, queued: [], deliveries: [] });
      case '/api/repos':
        return json({ repos: [{ name: 'new-app', full_name: 'acme/new-app', private: false, known: false }] });
      case '/api/issue-activity':
        return json({
          comments: [{ user: 'bot', body: 'PR #9을 올렸습니다.', created_at: '2026-12-14T06:00:00' }],
          pulls: [{ number: 9, url: 'https://github.com/o/r/pull/9', state: 'open' }],
          timeline: { total_seconds: 1500, closed: false, stages: { pending: 60, kickoff: 240, development: 1200 } }
        });
      case '/api/issues':
        // 이슈 등록(POST)은 만든 번호를 돌려준다
        if (route.request().method() === 'POST') return json({ status: 'success', issue: { number: 3, title: '', body: '' } });
        return json({ issues: ISSUES, repos: ['acme/movie'] });
      case '/api/settings':
        return json({
          roles: { developer: { model: 'qwen4-35b-a3b-mlx', preset: 'Qwen4 35B A3B' } },
          models: ['qwen4-35b-a3b-mlx', 'gemma-4-26b'],
          presets: ['Qwen4 35B A3B', 'Gemma 4'],
          defaults: { model: 'qwen4-35b-a3b-mlx', preset: 'Qwen4 35B A3B' }
        });
      case '/api/alerts':
        return json({
          push_key: 'k',
          alerts: [{ id: 'finding:acme/movie:CI', kind: '점검', text: 'movie 경고: main 브랜치에 CI 검사가 없습니다', anchor: null,
            finding: { repo: 'acme/movie', level: '경고', text: 'main 브랜치에 CI 검사가 없습니다', checked_at: '' } }]
        });
      default:
        return json({});
    }
  });
}

test.beforeEach(async ({ page }) => {
  await mockApi(page);
  await page.goto('/');
});

test('보드에 5단계 칸과 이슈 카드가 보이고, 상세 창에서 진행 기록을 본다', async ({ page }) => {
  // 제목은 앱 이름(.env의 APP_NAME, 없으면 프로젝트 폴더 이름)
  await expect(page).toHaveTitle(appName());
  const board = page.getByRole('region', { name: '대시보드' });
  for (const name of ['대기', '착수', '개발', 'QA', '종료']) {
    await expect(board.getByText(name, { exact: true }).first()).toBeVisible();
  }
  await page.getByRole('button', { name: '이슈 movie#1 상세보기' }).click();
  const dialog = page.getByRole('dialog', { name: '이슈: movie#1' });
  await expect(dialog.getByRole('link', { name: 'PR #9' })).toBeVisible();
  // 소요 시간: 진행 중이면 지금까지의 경과를 단계별로 보인다
  await expect(dialog.getByRole('group', { name: '소요 시간' })).toContainText('지금까지 25분');
  await expect(dialog.getByText('PR #9을 올렸습니다.')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
});

test('착수 질문에 보기를 골라 답하면 패널이 사라진다', async ({ page }) => {
  // 개발자가 질문 하나를 보낸 상태. 답을 보내면 목록이 비워진다
  let answered: unknown = null;
  const question = { question: '목록을 어떻게 나눌까요?', options: ['페이지 번호', '더 보기 버튼'], recommended: 0 };
  await page.route('**/api/kickoff/questions', route =>
    route.fulfill({ json: { questions: answered ? [] : [{ repo: 'acme/movie', issue_number: 1, requested_at: 'x', questions: [question] }] } })
  );
  await page.route('**/api/kickoff/answer', route => {
    answered = route.request().postDataJSON();
    return route.fulfill({ json: { status: 'success' } });
  });
  await page.reload();

  const panel = page.getByRole('region', { name: '착수 질문' });
  const group = panel.getByRole('group', { name: '1. 목록을 어떻게 나눌까요?' });
  // 개발자 추천이 미리 골라져 있다
  await expect(group.getByRole('radio', { name: /페이지 번호/ })).toBeChecked();
  await group.getByRole('radio', { name: /더 보기 버튼/ }).check();
  await panel.getByRole('button', { name: '답변 보내기' }).click();
  await expect(panel.getByRole('status')).toContainText('movie#1에 답했습니다');
  expect(answered).toEqual({ repo: 'acme/movie', issue_number: 1, answers: ['더 보기 버튼'] });
  await expect(panel.getByRole('group', { name: '1. 목록을 어떻게 나눌까요?' })).toBeHidden();
});

test('처음 보는 저장소를 고르면 레파지토리 설정 양식이 나온다', async ({ page }) => {
  await page.getByRole('button', { name: '이슈 등록', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '등록' });
  await expect(dialog.getByRole('group', { name: '레파지토리 설정' })).toBeVisible();
  // 스타일 칸은 프론트엔드 프레임워크를 고른 뒤에 나타난다 (v4.1.4)
  await expect(dialog.getByRole('radio', { name: 'vanilla-extract' })).toHaveCount(0);
  await dialog.getByRole('radio', { name: 'React' }).click();
  await expect(dialog.getByRole('radio', { name: 'vanilla-extract' })).toBeVisible();
});

test('탭 없이 한 화면이고, 현황판의 단계를 누르면 보드의 그 칸으로 이동한다', async ({ page }) => {
  await expect(page.getByRole('tab')).toHaveCount(0);
  await page.getByRole('button', { name: /^종료 1,/ }).click();
  await expect(page.locator('#stage-closed')).toBeFocused();
});

test('칸을 접으면 카드가 숨고, 현황판에서 누르면 다시 펼쳐진다', async ({ page }) => {
  const card = page.getByRole('button', { name: '이슈 movie#1 상세보기' });
  await page.getByRole('heading', { level: 2, name: '개발' }).click();
  await expect(card).toBeHidden();
  await page.getByRole('button', { name: /^개발 1,/ }).click();
  await expect(card).toBeVisible();
});

test('현황판 위 점검 알림에서 바로 이슈를 등록한다', async ({ page }) => {
  const panel = page.getByRole('region', { name: '알림' });
  const request = page.waitForRequest(r => r.url().endsWith('/api/issues') && r.method() === 'POST');
  await panel.getByRole('button', { name: 'main 브랜치에 CI 검사가 없습니다: 이슈 등록' }).click();
  expect((await request).postDataJSON()).toMatchObject({ repo: 'acme/movie', priority: '보통' });
  await expect(panel.getByText('등록됨 movie#3')).toBeVisible();
});

test('로고를 눌러 개발자의 모델과 preset을 고른다', async ({ page }) => {
  await page.getByRole('banner').getByRole('button', { name: /설정$/ }).click();
  const dialog = page.getByRole('dialog', { name: '설정' });
  await dialog.getByLabel('Preset').selectOption('Gemma 4');
  const request = page.waitForRequest(r => r.url().endsWith('/api/settings') && r.method() === 'PUT');
  await dialog.getByRole('button', { name: '저장' }).click();
  expect((await request).postDataJSON().roles.developer.preset).toBe('Gemma 4');
});

test('푸시 알림을 누르고 들어오면 그 알림에 초점이 간다', async ({ page }) => {
  await page.goto('/?alert=' + encodeURIComponent('finding:acme/movie:CI'));
  await expect(page.locator('[id="alert-finding:acme/movie:CI"]')).toBeFocused();
});

test('접은 칸은 새로 열어도 접혀 있다', async ({ page }) => {
  const card = page.getByRole('button', { name: '이슈 movie#1 상세보기' });
  await page.getByRole('heading', { level: 2, name: '개발' }).click();
  await expect(card).toBeHidden();
  // 접은 상태가 저장된 뒤에 새로 연다 (toggle 이벤트는 한 박자 늦게 온다)
  await page.waitForFunction(() => localStorage.getItem('pixelcorp:open:stage:development') === '0');
  await page.reload();
  await expect(card).toBeHidden();
});

test.describe('모바일', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('현황판 다섯 칸이 휴대폰 한 줄에 들어간다', async ({ page }) => {
    const board = page.getByRole('region', { name: '현황판' });
    const boxes = await board.getByRole('button').evaluateAll(els => els.map(e => e.getBoundingClientRect()));
    expect(boxes).toHaveLength(5);
    // 모두 같은 줄(같은 top)이고 화면 폭을 넘지 않는다
    expect(new Set(boxes.map(b => Math.round(b.top))).size).toBe(1);
    expect(Math.max(...boxes.map(b => b.right))).toBeLessThanOrEqual(390);
  });

  test('맨 위에서 아래로 당겼다 놓으면 목록을 새로 읽는다', async ({ page }) => {
    // 첫 화면을 다 읽은 뒤에 당긴다: 그 전에는 터치를 듣지 않고, 첫 조회를 새로 읽은 것으로 잘못 볼 수 있다
    await expect(page.getByRole('button', { name: '이슈 movie#1 상세보기' })).toBeVisible();
    const reload = page.waitForRequest(r => new URL(r.url()).pathname === '/api/issues' && r.method() === 'GET');
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: 200, y: 150 }] });
    for (let i = 1; i <= 10; i++) {
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: 200, y: 150 + i * 15 }] });
    }
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await reload;
  });

  test('뒤로가기 버튼을 누르면 열린 상세 창만 닫히고 페이지는 그대로다', async ({ page }) => {
    await page.getByRole('button', { name: '이슈 movie#1 상세보기' }).tap();
    const dialog = page.getByRole('dialog', { name: '이슈: movie#1' });
    await expect(dialog).toBeVisible();

    await page.goBack();
    await expect(dialog).toBeHidden();
    await expect(page.getByRole('region', { name: '현황판' })).toBeVisible();
  });

  test('X로 닫은 뒤 다시 열어도 뒤로가기 한 번에 닫힌다', async ({ page }) => {
    const open = page.getByRole('button', { name: '이슈 등록', exact: true });
    await open.tap();
    const dialog = page.getByRole('dialog', { name: '등록' });
    await dialog.getByRole('button', { name: '닫기' }).tap();
    await expect(dialog).toBeHidden();

    await open.tap();
    await expect(dialog).toBeVisible();
    await page.goBack();
    await expect(dialog).toBeHidden();
  });

});
