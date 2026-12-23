import type { ServerStatus } from './api';
import { displayRepo, issueRef } from './format';

/** 현황판 아래 "지금 하는 일" 한 줄과, 누르면 이동할 이슈 */
export interface WorkLine {
  text: string;
  target: { repo: string; id: number } | null;
}

// 번호 끝자리를 읽은 소리에 받침이 있으면 '을', 없으면 '를' (영·일·삼·육·칠·팔 → 을, 이·사·오·구 → 를. 예: #10을, #32를)
const objectParticle = (id: number) => ('013678'.includes(String(id % 10)) ? '을' : '를');

const parseKey = (key: string) => {
  const m = /^(.+)#(\d+)$/.exec(key.replace(/^bot:/, ''));
  return m ? { repo: m[1], id: Number(m[2]) } : null;
};

const line = (target: { repo: string; id: number }, doing: string): WorkLine => ({
  text: `지금은 개발자가 ${issueRef(target.repo, target.id)}${objectParticle(target.id)} ${doing} 중입니다.`,
  target
});

/** 지금 하는 일 한 가지: 모델 작업(착수·개발) → PR 수정 → 디자인 기준 작성 → 새 프로젝트 준비 → PR의 CI·리뷰 기다림 순으로 가장 앞선 것만 말한다.
 *  에이전트는 개발자 하나라 모든 일의 담당자는 개발자다 (2026-12-23 대표 결정) */
export function describeWork(status: ServerStatus): WorkLine {
  const cur = status.current;
  if (cur) {
    const target = { repo: cur.repo, id: cur.issue };
    // 착수: 개발자가 이슈를 보고 대표에게 물을 것을 정리한다
    if (cur.stage === 'kickoff') return line(target, '착수 검토');
    return line(target, '작업');
  }
  // 봇 PR은 보드에 카드가 없어 누르면 이동할 곳이 없다. 고치는 목록에는 bot: 머리말 없이 오므로 감시 목록으로 알아본다
  const isBot = (t: { repo: string; id: number }) => status.deliveries.includes(`bot:${t.repo}#${t.id}`);
  const fixing = (status.fixing ?? []).map(parseKey).find(Boolean);
  if (fixing) return { ...line(fixing, '작업'), target: isBot(fixing) ? null : fixing };
  // 새 프로젝트의 디자인 기준(DESIGN.md)도 개발자가 쓴다
  const designing = (status.designing ?? []).map(parseKey).find(Boolean);
  if (designing) {
    return { text: `지금은 개발자가 ${displayRepo(designing.repo)}의 디자인 기준을 정하는 중입니다.`, target: designing };
  }
  // 그 밖의 새 프로젝트 준비(ROADMAP 작성 등)는 PR 대기와 구분해 말한다
  const preparing = (status.preparing ?? []).map(parseKey).find(Boolean);
  if (preparing) {
    return { text: `지금은 개발자가 새 프로젝트 ${displayRepo(preparing.repo)}를 준비하는 중입니다.`, target: preparing };
  }
  const skipKeys = new Set(status.preparing ?? []);
  const watching = status.deliveries.filter(k => !skipKeys.has(k)).map(parseKey).find(Boolean);
  if (watching) {
    return { text: `지금은 개발자가 ${issueRef(watching.repo, watching.id)}의 CI와 리뷰 결과를 기다리는 중입니다.`, target: isBot(watching) ? null : watching };
  }
  return { text: '지금은 쉬고 있습니다.', target: null };
}
