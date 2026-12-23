/**
 * 백엔드 API 클라이언트
 * 모든 GitHub 작업은 백엔드 프록시를 통해 수행되며, 브라우저에 토큰을 노출하지 않는다.
 * Caddy가 X-API-Key 헤더를 주입하므로 프론트엔드는 인증을 알 필요가 없다.
 */

import { z } from 'zod';
import { normalizeStage } from './stages';

// 서버 응답은 외부 입력이므로 Zod로 검증한 뒤 타입을 얻는다 (타입 단언 없음)
export const PRIORITIES = ['높음', '보통', '낮음'] as const;
export type IssuePriority = (typeof PRIORITIES)[number];

const repoInfoSchema = z.object({
  name: z.string(),
  full_name: z.string(),
  private: z.boolean(),
  // 대시보드가 이미 아는 저장소인지 (모르면 이슈 등록 창이 프로젝트 설정 양식을 보여 준다)
  known: z.boolean().optional()
});

const issueSchema = z.object({
  id: z.number(),
  title: z.string(),
  // 옛 단계 라벨(기획 및 디자인·디자인·배포)은 지금 단계로, 모르는 값은 대기로 맞춰 화면 어디서나 같은 단계 id를 쓴다
  stage: z.string().transform(normalizeStage),
  repo: z.string(),
  labels: z.array(z.string()),
  // 이슈 상세 내용 (상세 창에 표시)
  body: z.string().optional(),
  // 라벨이 오타이거나 없으면 '보통'으로 취급
  priority: z.enum(PRIORITIES).catch('보통'),
  // 닫힌 시각 (종료된 이슈만). 점검 탭이 최근에 자동 처리된 항목을 알아보는 데 쓴다
  closed_at: z.string().nullish(),
  // 등록 시각. 대기 칸을 등록순으로 보여 주는 데 쓴다 (예전 서버 응답에는 없을 수 있다)
  created_at: z.string().nullish(),
  // 서버가 스스로 넘기지 못해 대표가 봐야 하는 이슈 (카드에 "멈춤"으로 보인다)
  stopped: z.boolean().optional()
});

// failed_repos: 서버가 GitHub에서 읽지 못한 저장소 (예전 서버 응답에는 없다)
const issueListSchema = z.object({ issues: z.array(z.unknown()), failed_repos: z.array(z.string()).optional() });

const createdIssueSchema = z.object({
  number: z.number(),
  title: z.string(),
  body: z.string(),
  // 점검 이슈가 이미 열려 있어 새로 만들지 않고 기존 이슈를 돌려준 경우
  existing: z.boolean().optional()
});

// 착수 질문: 개발자가 대표에게 한 객관식 질문 (보기 2~4개와 개발자 추천 하나)
const kickoffQuestionSchema = z.object({
  question: z.string(),
  options: z.array(z.string()).min(2),
  recommended: z.number()
});
const pendingQuestionSchema = z.object({
  repo: z.string(),
  issue_number: z.number(),
  requested_at: z.string().nullish(),
  questions: z.array(kickoffQuestionSchema).min(1)
});

// 비서용 서버 현황: LLM 상태, 실행 중인 작업(없으면 null), 줄 선 이슈와 PR 감시 중인 이슈(둘 다 저장소#번호)
const serverStatusSchema = z.object({
  llm: z.string(),
  current: z
    // step: 옛 단계의 문서 구분. 서버는 늘 null을 보낸다 (응답 형식 호환)
    .object({ repo: z.string(), issue: z.number(), stage: z.string(), started_at: z.number(), step: z.string().nullish() })
    .nullable(),
  queued: z.array(z.string()),
  deliveries: z.array(z.string()),
  // 모델이 PR을 고치는 중인 이슈(저장소#번호, 봇 PR은 bot: 머리말). 예전 서버 응답에는 없을 수 있다
  fixing: z.array(z.string()).optional(),
  // 옛 서버의 병합 뒤 확인 목록. 지금은 쓰지 않고 응답 형식 호환으로만 받는다
  verifying: z.array(z.string()).optional(),
  // 새 프로젝트를 준비 중인 계획 이슈 (v3.2.0)
  preparing: z.array(z.string()).optional(),
  // 그중 개발자가 디자인 기준(DESIGN.md)을 쓰는 중인 계획 이슈 (예전 서버 응답에는 없을 수 있다)
  designing: z.array(z.string()).optional(),
  // PR 감시 시작 시각(유닉스 초)과 남은 GitHub 요청 수 (예전 서버 응답에는 없을 수 있다)
  delivery_since: z.record(z.string(), z.number()).optional(),
  github_remaining: z.number().nullable().optional()
});

// 상세 창용 진행 기록: 최근 코멘트, 이 이슈의 에이전트 PR, 소요 시간(전체와 단계별 초. 종료 전이면 지금까지의 경과)
const issueActivitySchema = z.object({
  comments: z.array(z.object({ user: z.string(), body: z.string(), created_at: z.string(), url: z.string().optional() })),
  pulls: z.array(z.object({ number: z.number(), url: z.string(), state: z.string() })),
  timeline: z
    .object({ total_seconds: z.number(), stages: z.record(z.string(), z.number()), closed: z.boolean() })
    .optional(),
  // 디자인 QA: 레퍼런스와 같은 크기로 찍어 비교한 점수·차이와 캡처 주소 (화면 작업 PR만, 없으면 null)
  design_qa: z
    .object({
      score: z.number().nullable(),
      pass_score: z.number(),
      // 화면 대상: PC Only면 데스크톱 그림만, Mobile Only면 모바일 그림만 내려온다
      target: z.enum(['responsive', 'pc', 'mobile']).optional(),
      diffs: z.array(z.string()),
      images: z.record(z.string(), z.string())
    })
    .nullable()
    .optional(),
  // 손으로 종료해 멈춘 계획 이슈라 다음 단계를 시작할 수 있는지 (예전 서버 응답에는 없을 수 있다)
  next_stage_ready: z.boolean().optional()
});

// 점검 화면: 저장소별 버전·PR 현황과 이상 항목 (등급 심각·경고·주의·정상)
export const HEALTH_LEVELS = ['심각', '경고', '주의', '정상'] as const;
const healthLevel = z.enum(HEALTH_LEVELS);
const repoHealthSchema = z.object({
  checked_at: z.string(),
  repos: z.array(
    z.object({
      repo: z.string(),
      url: z.string(),
      version: z.string().nullable(),
      release: z.string().nullable(),
      open_pull_count: z.number(),
      latest_pull: z
        .object({ number: z.number(), title: z.string(), url: z.string(), state: z.string(), created_at: z.string() })
        .nullable(),
      ci: z.string().nullable(),
      level: healthLevel,
      findings: z.array(z.object({ level: healthLevel, text: z.string() }))
    })
  )
});

export type RepoInfo = z.infer<typeof repoInfoSchema>;
export type HealthLevel = (typeof HEALTH_LEVELS)[number];
export type RepoHealth = z.infer<typeof repoHealthSchema>;
export type IssueActivity = z.infer<typeof issueActivitySchema>;

/** 프로젝트 설정 양식: 서버가 이 값으로 그 저장소의 AGENTS.md를 만든다. 유형·화면 대상과 고른 스택 */
export type ProjectType = 'frontend' | 'backend' | 'fullstack' | 'monorepo';
export type ScreenTarget = 'responsive' | 'pc' | 'mobile';
export interface ProjectForm {
  overview: string;
  stack: string[];
  package_manager: string;
  features: string;
  design_refs: string;
  apis: string;
  project_type: ProjectType;
  target: ScreenTarget;
  monorepo_tool?: string;
  frontend?: string;
  style?: string;
  state?: string;
  backend_framework?: string;
  /** BaaS / 간이 서버 (프론트엔드 유형만) */
  baas?: string;
  db?: string;
  orm?: string;
  /** Java 빌드 도구 (Spring Boot일 때만) */
  build_tool?: string;
  /** 컴포넌트 문서 도구 (넣지 않음·Storybook, Vue면 Histoire도. 화면 프레임워크를 고른 뒤) */
  component_docs?: string;
}

// 설정: 개발자의 모델과 preset (LM Studio 목록에서 고른다. 에이전트는 개발자 하나)
const rolePickSchema = z.object({ model: z.string(), preset: z.string() });
const settingsSchema = z.object({
  roles: z.object({ developer: rolePickSchema }),
  models: z.array(z.string()),
  presets: z.array(z.string()),
  defaults: z.object({ model: z.string(), preset: z.string() })
});
export type AgentSettings = z.infer<typeof settingsSchema>;
export type AgentRole = keyof AgentSettings['roles'];
export type ApiIssue = z.infer<typeof issueSchema>;
/** 이슈 목록과, 이번에 다 읽지 못한 저장소 */
export interface IssueList {
  issues: ApiIssue[];
  failedRepos: string[];
}
export type CreatedIssue = z.infer<typeof createdIssueSchema>;
export type KickoffQuestion = z.infer<typeof kickoffQuestionSchema>;
export type PendingQuestion = z.infer<typeof pendingQuestionSchema>;
export type ServerStatus = z.infer<typeof serverStatusSchema>;

const API_BASE = '/api';

// 마지막으로 받은 이슈 목록을 브라우저에 보관해 두고, 다음에 열 때 먼저 보여 준다 (GitHub 조회는 몇 초 걸린다)
const ISSUE_CACHE_KEY = 'pixelcorp:issues';

export const issueCache = {
  /** 보관한 목록 (없거나 형식이 맞지 않으면 null) */
  read(): ApiIssue[] | null {
    try {
      const parsed = z.array(issueSchema).safeParse(JSON.parse(localStorage.getItem(ISSUE_CACHE_KEY) ?? 'null'));
      return parsed.success ? parsed.data : null;
    } catch {
      return null;
    }
  },
  write(issues: ApiIssue[]) {
    try {
      localStorage.setItem(ISSUE_CACHE_KEY, JSON.stringify(issues));
    } catch {
      // 저장 공간이 없거나 막혀 있으면 보관만 건너뛴다 (화면 동작에는 영향 없음)
    }
  }
};

async function request<S extends z.ZodType>(path: string, schema: S, options?: RequestInit): Promise<z.infer<S>> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...options?.headers
    }
  });

  if (!response.ok) {
    // 서버가 보낸 detail 사유가 있으면 함께 보여 준다
    const detail = await response.json().then((b: { detail?: unknown }) => (typeof b.detail === 'string' ? b.detail : '')).catch(() => '');
    // 화면이 서버 사유만 골라 보일 수 있게 cause에도 담는다
    throw new Error(`API 요청 실패: ${response.status} ${detail || response.statusText}`, { cause: detail });
  }

  const parsed = schema.safeParse(await response.json());
  if (!parsed.success) {
    // 서버 응답 형식이 약속과 다르면 화면에 잘못된 데이터가 들어가지 않도록 막는다
    throw new Error(`API 응답 형식 오류: ${path} (${parsed.error.issues[0]?.message ?? '알 수 없음'})`);
  }
  return parsed.data;
}

// 본문을 쓰지 않는 요청(변경 계열)은 JSON 객체이기만 하면 통과
const anyObject = z.object({}).loose();

export const api = {
  /** 저장소 목록 조회 (이슈 등록 모달용) */
  async getRepos(): Promise<RepoInfo[]> {
    const data = await request('/repos', z.object({ repos: z.array(repoInfoSchema) }));
    return data.repos;
  },

  /** 이슈 목록 조회 (대시보드용). 이슈 하나의 형식이 틀려도 나머지는 보이도록 하나씩 검증한다 */
  async getIssues(): Promise<IssueList> {
    const data = await request('/issues', issueListSchema);
    const issues: ApiIssue[] = [];
    const failed = new Set(data.failed_repos);
    for (const raw of data.issues) {
      const parsed = issueSchema.safeParse(raw);
      if (parsed.success) {
        issues.push(parsed.data);
        continue;
      }
      console.error('형식이 맞지 않는 이슈를 건너뜁니다:', parsed.error.issues[0]?.message);
      // 어느 저장소의 것인지 알면 다 읽지 못한 저장소로 알린다
      const repo = z.object({ repo: z.string() }).safeParse(raw);
      if (repo.success) failed.add(repo.data.repo);
    }
    // 하나도 맞지 않으면 응답 자체가 약속과 다른 것이다
    if (data.issues.length > 0 && issues.length === 0) throw new Error('API 응답 형식 오류: /issues');
    return { issues, failedRepos: [...failed] };
  },

  /** 이슈 진행 기록 (상세 창) */
  async getIssueActivity(repo: string, number: number): Promise<IssueActivity> {
    const query = new URLSearchParams({ repo, number: String(number) });
    return request(`/issue-activity?${query}`, issueActivitySchema);
  },

  /** 저장소 점검 결과 */
  async getRepoHealth(): Promise<RepoHealth> {
    return request('/repo-health', repoHealthSchema);
  },

  /** 비서용 서버 현황 조회 */
  async getStatus(): Promise<ServerStatus> {
    return request('/status', serverStatusSchema);
  },

  /** 이슈 생성 */
  async createIssue(repo: string, title: string, description: string, priority?: IssuePriority, project?: ProjectForm): Promise<CreatedIssue> {
    const data = await request('/issues', z.object({ issue: createdIssueSchema }), {
      method: 'POST',
      body: JSON.stringify({ repo, title, description, priority, project })
    });
    return data.issue;
  },

  /** 새 프로젝트: 저장소를 만들고 설정 → 개발 뼈대 → 문서 → 작업 이슈까지 서버가 자동으로 진행한다 */
  async createProject(name: string, isPrivate: boolean, project: ProjectForm): Promise<{ repo: string; issue: CreatedIssue }> {
    return request('/projects', z.object({ repo: z.string(), issue: createdIssueSchema }), {
      method: 'POST',
      body: JSON.stringify({ name, private: isPrivate, description: project.overview, project })
    });
  },

  /** 손으로 종료해 멈춘 단계 다음을 시작한다 (계획 이슈 번호) */
  async startNextStage(repo: string, issueId: number): Promise<void> {
    await request('/projects/next-stage', anyObject, {
      method: 'POST',
      body: JSON.stringify({ repo, issue_id: issueId })
    });
  },

  /** 단계 변경 (드래그 앤 드롭). 이슈 번호는 저장소마다 겹치므로 repo를 함께 보낸다 */
  async updateStage(repo: string, issueId: number, newStage: string): Promise<void> {
    await request('/update-stage', anyObject, {
      method: 'POST',
      body: JSON.stringify({ repo, issue_id: issueId, stage: newStage })
    });
  },

  /** 중요도 변경 */
  async updatePriority(repo: string, issueId: number, priority: IssuePriority): Promise<void> {
    await request('/update-priority', anyObject, {
      method: 'POST',
      body: JSON.stringify({ repo, issue_id: issueId, priority })
    });
  },

  /** 역할별 모델·preset과 고를 수 있는 목록 */
  async getSettings(): Promise<AgentSettings> {
    return request('/settings', settingsSchema);
  },

  /** 역할별 모델·preset 저장 (다음 작업부터 쓴다) */
  async saveSettings(roles: Partial<Record<AgentRole, { model: string; preset: string }>>): Promise<AgentSettings> {
    return request('/settings', settingsSchema, { method: 'PUT', body: JSON.stringify({ roles }) });
  },

  /** 대표의 답을 기다리는 착수 질문 목록 */
  async getKickoffQuestions(): Promise<PendingQuestion[]> {
    const data = await request('/kickoff/questions', z.object({ questions: z.array(pendingQuestionSchema) }));
    return data.questions;
  },

  /** 착수 질문에 답한다: 질문 순서대로 고른 보기(또는 직접 적은 답) */
  async answerKickoff(repo: string, issueNumber: number, answers: string[]): Promise<void> {
    await request('/kickoff/answer', anyObject, {
      method: 'POST',
      // 이슈 번호는 저장소마다 겹치므로 저장소를 함께 보낸다
      body: JSON.stringify({ repo, issue_number: issueNumber, answers })
    });
  }
};
