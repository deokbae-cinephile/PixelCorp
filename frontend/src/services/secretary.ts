import type { ApiIssue, RepoHealth, ServerStatus } from './api';
import { displayRepo, issueAnchor, issueRef, KICKOFF_ANCHOR } from './format';
import { AGENT_STAGES, STAGE_NAMES } from './stages';
import { findingIssue } from './inspection';

export type AlertKind = '이상' | '긴급' | '병목' | '점검';

/** 알림을 누르면 이동할 요소 id (v4.0.0에서 탭을 없애 화면 하나 안에서 이동한다) */
export interface AlertTarget {
  anchor: string;
}

/** 점검 알림이 가리키는 항목: 알림 안의 "이슈 등록" 버튼으로 바로 맡긴다 */
export interface AlertFinding {
  repo: string;
  level: '심각' | '경고';
  text: string;
  checkedAt: string;
}

export interface SecretaryAlert {
  kind: AlertKind;
  text: string;
  /** 이동할 곳 (서버·연결 문제처럼 갈 곳이 없으면 없음) */
  target?: AlertTarget;
  /** 점검 알림이면 등록할 항목 */
  finding?: AlertFinding;
}

// 에이전트 한 단계가 이 시간(분)을 넘겨 실행 중이면 지연으로 본다. 개발은 실행 제한이 40분이라 그보다 길게 잡는다
export const SLOW_RUN_MINUTES = 30;
export const SLOW_DEVELOPMENT_MINUTES = 45;

// PR 감시(CI·리뷰 반영·병합)가 이 시간(분)을 넘기면 지연으로 본다
export const SLOW_DELIVERY_MINUTES = 30;
// 남은 GitHub API 요청이 이보다 적으면 곧 모든 작업이 막힌다
export const GITHUB_LOW_REMAINING = 200;

// 대표가 보류한 이슈의 라벨 (서버 task_types와 같다). 옮기기 전까지 시작하지 않는 것이 정상이다
const HOLD_LABEL = 'status/hold';
const PLAN_ITEM = /<!--\s*plan-item:\s*parent=(\d+)\s+order=(\d+)\s*-->/;

/** 같은 계획의 앞 차례가 아직 열려 있어 기다리는 ROADMAP 작업인지 */
function waitsForTurn(issue: ApiIssue, issues: ApiIssue[]): boolean {
  const own = PLAN_ITEM.exec(issue.body ?? '');
  if (!own) return false;
  return issues.some(other => {
    if (other.repo !== issue.repo || other.stage === 'closed') return false;
    const item = PLAN_ITEM.exec(other.body ?? '');
    return item !== null && item[1] === own[1] && Number(item[2]) < Number(own[2]);
  });
}

/** 단계까지 담은 이슈 키: 칸을 옮기면 다시 센다 */
export const idleKey = (i: ApiIssue) => `${i.repo}#${i.id}:${i.stage}`;

/** 서버가 처리하는 칸에 있는데 실행·대기·PR 감시 어디에도 없는 이슈 (서버 재시작 등으로 흐름이 끊김).
 *  답을 기다리는 이슈, 멈춘 이슈, 보류한 이슈, 앞 차례를 기다리는 작업은 정상이라 뺀다 */
export function idleIssues(issues: ApiIssue[], status: ServerStatus, waiting: Array<{ repo: string; id: number }>): ApiIssue[] {
  const cur = status.current;
  const active = new Set([...status.queued, ...status.deliveries, ...(cur ? [`${cur.repo}#${cur.issue}`] : []), ...waiting.map(w => `${w.repo}#${w.id}`)]);
  return issues.filter(
    i => AGENT_STAGES.has(i.stage) && !i.stopped && !i.labels.includes(HOLD_LABEL) && !active.has(`${i.repo}#${i.id}`) && !waitsForTurn(i, issues)
  );
}

interface SecretaryInput {
  issues: ApiIssue[];
  /** 서버 현황 (아직 못 받았으면 null) */
  status: ServerStatus | null;
  /** 서버 현황 조회 실패 여부 (백엔드가 꺼졌을 가능성) */
  statusFailed: boolean;
  /** 실시간 연결이 완전히 끊겼는지 (재연결 중은 제외) */
  wsDown: boolean;
  /** 현재 시각(ms). 테스트에서 고정하려고 받는다 */
  now: number;
  /** 저장소 점검 결과 (아직 못 받았으면 null) */
  health?: RepoHealth | null;
  /** 개발자의 착수 질문에 대표의 답을 기다리는 이슈 */
  waiting?: Array<{ repo: string; id: number }>;
  /** 이어진 두 번의 조회에서 모두 처리 중인 작업이 없던 이슈(idleKey). 없으면 이번 조회만으로 알린다 */
  confirmedIdle?: Set<string>;
}

/** 비서가 알릴 내용을 이상 → 긴급 → 병목 순으로 모은다 */
export function secretaryAlerts({ issues, status, statusFailed, wsDown, now, health, waiting = [], confirmedIdle }: SecretaryInput): SecretaryAlert[] {
  const alerts: SecretaryAlert[] = [];
  const ref = (i: ApiIssue) => issueRef(i.repo, i.id);
  const toIssue = (repo: string, id: number): AlertTarget => ({ anchor: issueAnchor(repo, id) });

  // 이상: 서버·모델·연결 문제는 모든 작업을 멈추게 하므로 맨 위에 둔다
  if (statusFailed) alerts.push({ kind: '이상', text: '에이전트 서버에서 현황을 받지 못했습니다. 서버가 켜져 있는지 확인해 주세요.' });
  if (status && status.llm !== 'healthy') alerts.push({ kind: '이상', text: 'LM Studio(로컬 모델)가 응답하지 않습니다. 에이전트가 일을 하지 못합니다.' });
  if (wsDown) alerts.push({ kind: '이상', text: '실시간 연결이 끊겼습니다. 새로고침해 주세요.' });
  const remaining = status?.github_remaining;
  if (remaining != null && remaining < GITHUB_LOW_REMAINING) {
    alerts.push({ kind: '이상', text: `GitHub 요청 한도가 ${remaining}회 남았습니다. 소진되면 재설정(최대 1시간)까지 모든 작업이 멈춥니다.` });
  }

  // 긴급: 대표가 직접 해야 할 일과 중요도 높은 이슈
  if (waiting.length > 0) {
    alerts.push({
      kind: '긴급',
      text: `개발자가 답을 기다리는 이슈 ${waiting.length}건: ${waiting.map(w => issueRef(w.repo, w.id)).join(', ')}`,
      target: { anchor: KICKOFF_ANCHOR }
    });
  }
  // 서버가 스스로 넘기지 못해 멈춘 이슈: 대표가 확인하고 카드를 옮겨야 다시 진행된다
  const stopped = issues.filter(i => i.stopped && i.stage !== 'closed');
  if (stopped.length > 0) {
    alerts.push({ kind: '긴급', text: `멈춘 이슈 ${stopped.length}건: ${stopped.map(ref).join(', ')}. 상세보기에서 사유를 확인하세요.`, target: toIssue(stopped[0].repo, stopped[0].id) });
  }
  const high = issues.filter(i => i.priority === '높음' && i.stage !== 'closed');
  // 여러 건이면 첫 이슈 카드로 이동한다
  if (high.length > 0) {
    alerts.push({ kind: '긴급', text: `중요도 높음 이슈 ${high.length}건: ${high.map(ref).join(', ')}`, target: toIssue(high[0].repo, high[0].id) });
  }

  if (status) {
    // 병목: 오래 실행 중인 단계
    const cur = status.current;
    if (cur) {
      const minutes = Math.floor((now / 1000 - cur.started_at) / 60);
      if (minutes >= (cur.stage === 'development' ? SLOW_DEVELOPMENT_MINUTES : SLOW_RUN_MINUTES)) {
        alerts.push({ kind: '병목', text: `${issueRef(cur.repo, cur.issue)}의 ${STAGE_NAMES[cur.stage] ?? cur.stage} 단계가 ${minutes}분째 실행 중입니다.`, target: toIssue(cur.repo, cur.issue) });
      }
    }
    // 병목: 오래 걸리는 PR 감시 (CI 대기가 길거나 수정 라운드를 반복 중)
    for (const [key, since] of Object.entries(status.delivery_since ?? {})) {
      const minutes = Math.floor((now / 1000 - since) / 60);
      if (minutes >= SLOW_DELIVERY_MINUTES) {
        const [r, n] = key.split('#');
        // 새 프로젝트 준비도 같은 목록에 담겨 온다: PR 감시와 구분해 말한다
        const text = status.preparing?.includes(key)
          ? `${displayRepo(r)}의 새 프로젝트 준비가 ${minutes}분째 진행 중입니다.`
          : `${issueRef(r, Number(n))}의 PR 감시(CI·리뷰 반영)가 ${minutes}분째 진행 중입니다.`;
        alerts.push({ kind: '병목', text, target: toIssue(r, Number(n)) });
      }
    }
    // 병목: 흐름이 끊긴 이슈. 카드를 막 옮긴 순간에는 아직 줄에 없을 수 있어, 두 번 이어서 확인된 것만 알린다
    const stalled = idleIssues(issues, status, waiting).filter(i => !confirmedIdle || confirmedIdle.has(idleKey(i)));
    for (const i of stalled) {
      // 서버의 복구 순찰이 10분마다 끊긴 작업을 다시 시작하므로(같은 단계 3번까지) 칸을 옮기라고 하지 않는다
      alerts.push({ kind: '병목', text: `${ref(i)}이(가) ${STAGE_NAMES[i.stage]} 칸에 있지만 처리 중인 작업이 없습니다. 서버가 10분 안에 자동으로 다시 시작합니다. 계속 멈춰 있으면 이슈의 실패 코멘트를 확인하세요.`, target: toIssue(i.repo, i.id) });
    }
  }

  // 점검: 심각·경고 항목 중 아직 아무도 맡지 않은 것만 알린다 (주의는 급하지 않아 자동 점검만 등록한다).
  // 이미 이슈로 등록됐거나 24시간 안에 처리된 항목은 서버가 맡고 있으므로 알리지 않는다. 알림 안에서 바로 이슈로 등록한다
  for (const r of health?.repos ?? []) {
    const unhandled = r.findings.find(
      f => (f.level === '심각' || f.level === '경고') && !findingIssue(issues, r.repo, f.text, now)
    );
    if (!unhandled || (unhandled.level !== '심각' && unhandled.level !== '경고')) continue;
    alerts.push({
      kind: '점검',
      text: `${displayRepo(r.repo)} ${unhandled.level}: ${unhandled.text}`,
      finding: { repo: r.repo, level: unhandled.level, text: unhandled.text, checkedAt: health?.checked_at ?? '' }
    });
  }

  return alerts;
}
