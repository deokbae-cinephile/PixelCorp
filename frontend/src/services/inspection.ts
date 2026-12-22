import type { ApiIssue, IssuePriority } from './api';

// 같은 항목의 이슈를 다시 만들지 않도록 본문에 남기는 표식.
// 바뀌는 부분(: 또는 ( 뒤의 PR 번호·검사 이름)은 빼고, 건수·일수 같은 숫자는 N으로 바꿔 항목 종류만 남긴다 (서버 inspection_fix.finding_key와 같은 규칙)
export const findingKey = (text: string) => text.split(/[:(]/)[0].replace(/\d+(\.\d+)*/g, 'N').trim();
export const findingMarker = (text: string) => `<!-- inspection: ${findingKey(text)} -->`;

// 처리돼 닫힌 점검 이슈를 "처리됨"으로 보는 기간 (서버의 재등록 대기 24시간과 같다)
export const HANDLED_WINDOW_MS = 24 * 60 * 60 * 1000;

/** 점검 항목을 맡은 이슈: 열린 이슈(open) 또는 24시간 안에 처리돼 닫힌 이슈(handled). 아무도 안 맡았으면 undefined */
export function findingIssue(
  issues: ApiIssue[],
  repo: string,
  text: string,
  now: number
): { issue: ApiIssue; state: 'open' | 'handled' } | undefined {
  const marker = findingMarker(text);
  const same = issues.filter(i => i.repo === repo && (i.body ?? '').includes(marker));
  const open = same.find(i => i.stage !== 'closed');
  if (open) return { issue: open, state: 'open' };
  const handled = same.find(i => !!i.closed_at && now - Date.parse(i.closed_at) < HANDLED_WINDOW_MS);
  return handled ? { issue: handled, state: 'handled' } : undefined;
}

// 점검 등급 → 이슈 중요도 (서버 자동 점검과 같다)
export const LEVEL_PRIORITY: Record<'심각' | '경고' | '주의', IssuePriority> = { 심각: '높음', 경고: '보통', 주의: '낮음' };

/** 점검 항목으로 만드는 이슈의 제목과 본문 (같은 항목은 본문 첫 줄 표식으로 알아본다) */
export function findingIssueDraft(repo: string, level: string, text: string, checkedAt: string): { title: string; body: string } {
  const body = [
    findingMarker(text),
    `자동 점검에서 발견한 **${level}** 항목입니다.`,
    '',
    `- 저장소: ${repo}`,
    `- 항목: ${text}`,
    `- 점검 시각: ${checkedAt ? new Date(checkedAt).toLocaleString('ko-KR') : '-'}`,
    '',
    '원인을 확인해 고쳐 주세요. 저장소 설정(예: Dependabot 경고 켜기)처럼 코드로 고칠 수 없는 항목이면 이유와 대표가 할 일을 코멘트로 남겨 주세요.'
  ].join('\n');
  return { title: `[점검] ${text}`.slice(0, 120), body };
}
