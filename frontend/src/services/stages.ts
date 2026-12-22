// 이슈 단계(stage/* 라벨)의 화면 이름 (v4.0.0: 대기 → 기획 → 디자인 → 개발 → 종료).
// 라벨 kickoff는 기획, qa는 개발 안의 PR 감시라 화면에서는 개발로 부른다(라벨 이름은 기존 저장소 호환을 위해 그대로)
export const STAGE_NAMES: Record<string, string> = {
  pending: '대기',
  kickoff: '기획',
  design: '디자인',
  development: '개발',
  qa: '개발',
  closed: '종료'
};

// 보드·현황판의 칸 순서 (PR 감시 중인 qa 이슈는 개발 칸에 놓는다)
export const BOARD_STAGES = ['pending', 'kickoff', 'design', 'development', 'closed'] as const;

/** 이 단계의 이슈가 놓이는 칸 (qa → development) */
export const boardStage = (stage: string): string => (stage === 'qa' ? 'development' : stage);

// 에이전트·서버가 처리하는 단계 (이 칸에 있는데 실행·대기·PR 감시 어디에도 없으면 멈춘 것)
export const AGENT_STAGES = new Set(['kickoff', 'design', 'development', 'qa']);

// 없앤 단계 라벨이 남은 이슈를 보일 칸 (옛 기획 및 디자인 → 착수, 옛 배포 → QA. 서버가 처리할 때 라벨도 옮긴다)
const LEGACY_STAGES: Record<string, string> = { planning: 'kickoff', deploy: 'qa' };

/** 화면에서 쓸 단계 id (소문자, 옛 단계는 지금 단계로, 모르는 값은 대기) */
export function normalizeStage(stage?: string | null): string {
  const value = (stage ?? '').toLowerCase();
  const mapped = LEGACY_STAGES[value] ?? value;
  return mapped in STAGE_NAMES ? mapped : 'pending';
}

/** 대기 칸의 차례: 중요도 높음이 맨 앞이고, 그 밖에는 보통·낮음 구분 없이 먼저 등록한 순서 (서버가 줄 세우는 순서와 같다) */
export function byQueueOrder<T extends { priority: string; created_at?: string | null; id: number }>(a: T, b: T): number {
  const high = Number(b.priority === '높음') - Number(a.priority === '높음');
  if (high !== 0) return high;
  // 등록 시각이 없으면(예전 서버 응답) 이슈 번호로 가늠한다
  const time = (a.created_at ?? '').localeCompare(b.created_at ?? '');
  return time !== 0 ? time : a.id - b.id;
}
