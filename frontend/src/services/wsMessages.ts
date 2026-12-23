import { z } from 'zod';
import { PRIORITIES, type ApiIssue } from './api';
import { normalizeStage } from './stages';

// 서버가 WebSocket으로 보내는 "바뀐 내용" 알림 (외부 입력이므로 Zod로 검증)
const stageMessage = z.object({
  type: z.literal('issue_updated'),
  issue_id: z.number(),
  repo: z.string(),
  // 이슈 목록과 같은 규칙으로 단계 id를 맞춘다 (옛 단계는 지금 단계로)
  new_stage: z.string().transform(normalizeStage)
});

const priorityMessage = z.object({
  type: z.literal('priority_updated'),
  issue_id: z.number(),
  repo: z.string(),
  priority: z.enum(PRIORITIES)
});

const messageSchema = z.discriminatedUnion('type', [stageMessage, priorityMessage]);

/**
 * 알림에 담긴 변경을 이슈 목록에 바로 적용한다 (GitHub에서 전체 목록을 다시 읽기 전에 화면을 먼저 맞추기 위함).
 * 알 수 없는 알림이거나 대상 이슈가 없으면 목록을 그대로 돌려준다.
 */
export function applyWsMessage(issues: ApiIssue[], raw: unknown): ApiIssue[] {
  const parsed = messageSchema.safeParse(raw);
  if (!parsed.success) return issues;
  const msg = parsed.data;

  // 이슈 번호는 저장소마다 겹치므로 저장소까지 같아야 같은 이슈로 본다
  return issues.map(issue => {
    if (issue.id !== msg.issue_id || issue.repo !== msg.repo) return issue;
    return msg.type === 'issue_updated' ? { ...issue, stage: msg.new_stage } : { ...issue, priority: msg.priority };
  });
}

// GitHub 목록을 다시 읽어야 하는 알림: 이슈가 생기거나 단계 라벨이 바뀌었을 수 있는 경우만
// (QA 진행·에이전트 시작·중요도 변경 등은 목록을 바꾸지 않거나 위에서 바로 적용되므로 다시 읽지 않는다)
const RELOAD_TYPES = new Set(['issue_created', 'issue_updated', 'agent_finished']);

/** 이 알림 뒤에 이슈 목록 전체를 다시 읽어야 하는지 */
export function needsIssueReload(raw: unknown): boolean {
  return typeof raw === 'object' && raw !== null && 'type' in raw && typeof raw.type === 'string' && RELOAD_TYPES.has(raw.type);
}


// 알림마다 이슈 번호의 이름이 다르다 (단계·중요도 변경은 issue_id, 에이전트·PR 감시·질문은 issue)
const issueMention = z.object({ repo: z.string(), issue: z.number().optional(), issue_id: z.number().optional() });

/** 이 이슈에 대한 알림인지 (상세 창이 진행 기록을 다시 읽을지 정한다) */
export function isAboutIssue(raw: unknown, repo: string, id: number): boolean {
  const parsed = issueMention.safeParse(raw);
  return parsed.success && parsed.data.repo === repo && (parsed.data.issue ?? parsed.data.issue_id) === id;
}
