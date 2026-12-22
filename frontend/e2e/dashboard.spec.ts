import { test, expect, type Page } from '@playwright/test';
import { appName } from '../appName.ts';

// 화면 흐름만 검사하도록 API 응답을 가짜로 돌려준다 (실제 서버·GitHub에 접속하지 않는다)
const ISSUES = [
  { id: 1, title: '프로젝트 시작', stage: 'development', repo: 'deokbae-cinephile/movie', labels: [], priority: '높음', body: '첫 이슈' },
  { id: 2, title: '문서 정리', stage: 'closed', repo: 'deokbae-cinephile/movie', labels: [], priority: '보통', body: '' }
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
        return json({ repos: [{ name: 'new-app', full_name: 'deokbae-cinephile/new-app', private: false, known: false }] });
      case '/api/issue-activity':
        return json({
          comments: [{ user: 'bot', body: 'PR #9을 올렸습니다.', created_at: '2026-12-14T06:00:00' }],
          pulls: [{ number: 9, url: 'https://github.com/o/r/pull/9', state: 'open' }],
          timeline: { total_seconds: 1500, closed: false, stages: { pending: 60, kickoff: 240, development: 1200 } }
        });
      case '/api/issues':
        // 이슈 등록(POST)은 만든 번호를 돌려준다
        if (route.request().method() === 'POST') return json({ status: 'success', issue: { number: 3, title: '', body: '' } });
        return json({ issues: ISSUES, repos: ['deokbae-cinephile/movie'] });
      case '/api/settings':
        return json({
          roles: {
            planner: { model: 'qwen4-35b-a3b-mlx', preset: 'Qwen4 35B A3B' },
            designer: { model: 'qwen4-35b-a3b-mlx', preset: 'Qwen4 35B A3B' },
            developer: { model: 'qwen4-35b-a3b-mlx', preset: 'Qwen4 35B A3B' }
          },
          models: ['qwen4-35b-a3b-mlx', 'gemma-4-26b'],
          presets: ['Qwen4 35B A3B', 'Gemma 4'],
          defaults: { model: 'qwen4-35b-a3b-mlx', preset: 'Qwen4 35B A3B' }
        });
      case '/api/repo-health':
        return json({
          checked_at: '2026-12-15T01:00:00Z',
          repos: [{
            repo: 'deokbae-cinephile/movie', url: 'https://github.com/deokbae-cinephile/movie', version: '0.1.0', release: 'v0.1.0',
            open_pull_count: 1, latest_pull: null, ci: 'none', level: '경고',
            findings: [{ level: '경고', text: 'main 브랜치에 CI 검사가 없습니다' }]
          }]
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
  for (const name of ['대기', '기획', '디자인', '개발', '종료']) {
    await expect(board.getByText(name, { exact: true }).first()).toBeVisible();
  }
  await page.getByRole('button', { name: '이슈 movie#1 상세 열기' }).click();
  const dialog = page.getByRole('dialog', { name: '이슈: movie#1' });
  await expect(dialog.getByRole('link', { name: 'PR #9' })).toBeVisible();
  // 소요 시간: 진행 중이면 지금까지의 경과를 단계별로 보인다
  await expect(dialog.getByRole('group', { name: '소요 시간' })).toContainText('지금까지 25분');
  await expect(dialog.getByText('PR #9을 올렸습니다.')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
});

test('착수 질문에 보기를 골라 답하면 패널이 사라진다', async ({ page }) => {
  // 기획자가 질문 하나를 보낸 상태. 답을 보내면 목록이 비워진다
  let answered: unknown = null;
  const question = { question: '목록을 어떻게 나눌까요?', options: ['페이지 번호', '더 보기 버튼'], recommended: 0 };
  await page.route('**/api/kickoff/questions', route =>
    route.fulfill({ json: { questions: answered ? [] : [{ repo: 'deokbae-cinephile/movie', issue_number: 1, requested_at: 'x', questions: [question] }] } })
  );
  await page.route('**/api/kickoff/answer', route => {
    answered = route.request().postDataJSON();
    return route.fulfill({ json: { status: 'success' } });
  });
  await page.reload();

  const panel = page.getByRole('region', { name: '착수 질문' });
  const group = panel.getByRole('group', { name: '1. 목록을 어떻게 나눌까요?' });
  // 기획자 추천이 미리 골라져 있다
  await expect(group.getByRole('radio', { name: /페이지 번호/ })).toBeChecked();
  await group.getByRole('radio', { name: /더 보기 버튼/ }).check();
  await panel.getByRole('button', { name: '답변 보내기' }).click();
  await expect(panel.getByRole('status')).toContainText('movie#1에 답했습니다');
  expect(answered).toEqual({ repo: 'deokbae-cinephile/movie', issue_number: 1, answers: ['더 보기 버튼'] });
  await expect(panel.getByRole('group', { name: '1. 목록을 어떻게 나눌까요?' })).toBeHidden();
});

test('처음 보는 저장소를 고르면 레파지토리 설정 양식이 나온다', async ({ page }) => {
  await page.getByRole('button', { name: '이슈 등록' }).click();
  const dialog = page.getByRole('dialog', { name: '등록' });
  await expect(dialog.getByRole('group', { name: '레파지토리 설정' })).toBeVisible();
  // 스타일 칸은 프론트엔드 프레임워크를 고른 뒤에 나타난다 (v4.1.4)
  await expect(dialog.getByRole('radio', { name: 'vanilla-extract' })).toHaveCount(0);
  await dialog.getByRole('radio', { name: 'React' }).click();
  await expect(dialog.getByRole('radio', { name: 'vanilla-extract' })).toBeVisible();
});

test('비서를 누르면 알림이 열리고 Escape로 닫힌다', async ({ page }) => {
  const button = page.getByRole('button', { name: /^비서/ });
  await button.click();
  await expect(page.getByRole('region', { name: '비서 알림' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('region', { name: '비서 알림' })).toBeHidden();
  await expect(button).toBeFocused();
});

test('탭 없이 한 화면이고, 현황판의 단계를 누르면 보드의 그 칸으로 이동한다', async ({ page }) => {
  await expect(page.getByRole('tab')).toHaveCount(0);
  await page.getByRole('button', { name: /^종료 1건/ }).click();
  await expect(page.locator('#stage-closed')).toBeFocused();
});

test('비서의 점검 알림에서 바로 이슈를 등록한다', async ({ page }) => {
  await page.getByRole('button', { name: /^비서/ }).click();
  const panel = page.getByRole('region', { name: '비서 알림' });
  const request = page.waitForRequest(r => r.url().endsWith('/api/issues') && r.method() === 'POST');
  await panel.getByRole('button', { name: 'main 브랜치에 CI 검사가 없습니다: 이슈 등록' }).click();
  const body = (await request).postDataJSON();
  expect(body).toMatchObject({ repo: 'deokbae-cinephile/movie', title: '[점검] main 브랜치에 CI 검사가 없습니다', priority: '보통' });
  await expect(panel.getByText('등록됨 movie#3')).toBeVisible();
});

test('비서 아래 설정에서 역할별 모델과 preset을 고른다', async ({ page }) => {
  await page.getByRole('button', { name: '설정' }).click();
  const dialog = page.getByRole('dialog', { name: '설정' });
  await expect(dialog.getByRole('group', { name: '디자이너' })).toBeVisible();
  await dialog.getByLabel('Preset').nth(1).selectOption('Gemma 4');
  const request = page.waitForRequest(r => r.url().endsWith('/api/settings') && r.method() === 'PUT');
  await dialog.getByRole('button', { name: '저장' }).click();
  expect((await request).postDataJSON().roles.designer.preset).toBe('Gemma 4');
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
    await page.getByRole('button', { name: '이슈 movie#1 상세 열기' }).tap();
    const dialog = page.getByRole('dialog', { name: '이슈: movie#1' });
    await expect(dialog).toBeVisible();

    await page.goBack();
    await expect(dialog).toBeHidden();
    await expect(page.getByRole('region', { name: '현황판' })).toBeVisible();
  });

  test('X로 닫은 뒤 다시 열어도 뒤로가기 한 번에 닫힌다', async ({ page }) => {
    const open = page.getByRole('button', { name: '이슈 등록' });
    await open.tap();
    const dialog = page.getByRole('dialog', { name: '등록' });
    await dialog.getByRole('button', { name: '닫기' }).tap();
    await expect(dialog).toBeHidden();

    await open.tap();
    await expect(dialog).toBeVisible();
    await page.goBack();
    await expect(dialog).toBeHidden();
  });

  test('비서 알림 목록도 뒤로가기로 닫힌다', async ({ page }) => {
    await page.getByRole('button', { name: /^비서/ }).tap();
    await expect(page.getByRole('region', { name: '비서 알림' })).toBeVisible();
    await page.goBack();
    await expect(page.getByRole('region', { name: '비서 알림' })).toBeHidden();
  });
});
