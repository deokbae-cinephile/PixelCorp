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

const line = (who: string, target: { repo: string; id: number }, doing: string): WorkLine => ({
  text: `지금은 ${who}가 ${issueRef(target.repo, target.id)}${objectParticle(target.id)} ${doing} 중입니다.`,
  target
});

/** 지금 하는 일 한 가지: 모델 작업(기획·디자인·개발) → PR 수정 → 병합 결과 확인 → PR의 CI·리뷰 기다림 순으로 가장 앞선 것만 말한다.
 *  담당자는 기획자(기획), 디자이너(디자인), 개발자(개발·PR 수정)다. 병합 뒤 기본 브랜치 CI 확인은 서버가 하는 일이라 담당자 없이 말한다 (v3.0.0) */
export function describeWork(status: ServerStatus): WorkLine {
  const cur = status.current;
  if (cur) {
    const target = { repo: cur.repo, id: cur.issue };
    if (cur.stage === 'kickoff') return line('기획자', target, '기획');
    // 디자인 단계(화면 작업만)는 디자이너가 화면 명세를 쓴다
    if (cur.stage === 'design') return line('디자이너', target, '디자인');
    return line('개발자', target, '작업');
  }
  const fixing = (status.fixing ?? []).map(parseKey).find(Boolean);
  if (fixing) return line('개발자', fixing, '작업');
  const verifying = (status.verifying ?? []).map(parseKey).find(Boolean);
  if (verifying) return { text: `지금은 ${issueRef(verifying.repo, verifying.id)}의 병합 결과를 확인하는 중입니다.`, target: verifying };
  // 새 프로젝트의 디자인 기준(DESIGN.md)은 디자이너가 쓴다 (2026-12-22 대표 요청)
  const designing = (status.designing ?? []).map(parseKey).find(Boolean);
  if (designing) {
    return { text: `지금은 디자이너가 ${displayRepo(designing.repo)}의 디자인 기준을 정하는 중입니다.`, target: designing };
  }
  // 그 밖의 새 프로젝트 준비(ROADMAP 작성 등)는 기획자의 일이라 PR 대기와 구분해 말한다
  const preparing = (status.preparing ?? []).map(parseKey).find(Boolean);
  if (preparing) {
    return { text: `지금은 기획자가 새 프로젝트 ${displayRepo(preparing.repo)}를 준비하는 중입니다.`, target: preparing };
  }
  const skipKeys = new Set([...(status.verifying ?? []), ...(status.preparing ?? [])]);
  const watching = status.deliveries.filter(k => !skipKeys.has(k)).map(parseKey).find(Boolean);
  if (watching) {
    return { text: `지금은 개발자가 ${issueRef(watching.repo, watching.id)}의 CI와 리뷰 결과를 기다리는 중입니다.`, target: watching };
  }
  return { text: '지금은 쉬고 있습니다.', target: null };
}
