import type { ProjectForm, ProjectType, ScreenTarget } from './api';

// 레파지토리 양식 (2026-12-22 대표 결정): 유형을 고르면 그 유형에 맞는 스택 칸만 보인다.
// 보이는 조건과 호환 도구 규칙은 서버(project_setup.py)와 같다. 서버도 유형에 맞지 않는 값은 버린다
export const PROJECT_TYPES: { id: ProjectType; label: string }[] = [
  { id: 'frontend', label: '프론트엔드' },
  { id: 'backend', label: '백엔드' },
  { id: 'fullstack', label: '풀스택' },
  { id: 'monorepo', label: '모노레포' }
];

export const TARGETS: { id: ScreenTarget; label: string }[] = [
  { id: 'responsive', label: '반응형 웹' },
  { id: 'pc', label: 'PC Only' },
  { id: 'mobile', label: 'Mobile Only' }
];

export type ChoiceKey = 'monorepo_tool' | 'frontend' | 'style' | 'state' | 'backend_framework' | 'baas' | 'db' | 'orm' | 'build_tool' | 'component_docs';

const hasFront = (t: ProjectType) => t !== 'backend';
const hasBack = (t: ProjectType) => t !== 'frontend';
const usesJava = (f: ProjectForm) => hasBack(f.project_type) && f.backend_framework === 'Spring Boot';
// 앞에서 고른 값에 따라 다음 칸을 보인다 (대표 요청): 모노레포는 도구를 고른 뒤 프론트엔드, 화면 스택은 프레임워크를 고른 뒤
const frontReady = (f: ProjectForm) => hasFront(f.project_type) && (f.project_type !== 'monorepo' || !!f.monorepo_tool);
const frontChosen = (f: ProjectForm) => frontReady(f) && !!f.frontend;
// 백엔드 프레임워크: 백엔드 유형은 바로, 풀스택·모노레포는 프론트엔드 프레임워크를 고른 뒤
const backReady = (f: ProjectForm) => hasBack(f.project_type) && (f.project_type === 'backend' || frontChosen(f));

/** 백엔드 프레임워크·DB에 맞는 ORM (MongoDB는 JPA·MyBatis·Drizzle가 지원하지 않는다) */
function ormOptions(f: ProjectForm): string[] {
  if (f.backend_framework === 'Spring Boot') return f.db === 'MongoDB' ? [] : ['Spring Data JPA', 'MyBatis'];
  return f.db === 'MongoDB' ? ['Prisma'] : ['Prisma', 'Drizzle ORM'];
}

/** 고르는 칸: 라벨, 선택지, 보이는 조건. 배열 순서가 화면 순서다 (2026-12-22 대표 결정: 앞 값이 뒤 칸의 선택지를 정하는 순서. 유형 → 모노레포 도구 → 화면 대상 → 프론트엔드 → 스타일 → 상태 → 컴포넌트 문서 → BaaS → 백엔드 → DB → ORM → 빌드 도구 → 패키지 매니저) */
export const CHOICE_FIELDS: { key: ChoiceKey; label: string; options: (form: ProjectForm) => string[]; show: (form: ProjectForm) => boolean }[] = [
  { key: 'monorepo_tool', label: '모노레포 도구', options: () => ['Turborepo', 'Nx'], show: f => f.project_type === 'monorepo' },
  { key: 'frontend', label: '프론트엔드 프레임워크', options: () => ['React', 'Next.js', 'Vue'], show: frontReady },
  { key: 'style', label: '스타일', options: () => ['Tailwind CSS', 'vanilla-extract', 'Sass'], show: frontChosen },
  // Zustand·Jotai는 React 전용, Pinia는 Vue 전용 (서버 project_setup과 같은 규칙)
  {
    key: 'state',
    label: '상태 관리',
    options: f => (f.frontend === 'Vue' ? ['TanStack Query', 'Pinia'] : ['TanStack Query', 'Zustand', 'Jotai']),
    show: frontChosen
  },
  // 컴포넌트 문서 도구는 고를 때만 넣는다 (2026-12-22 대표 결정: 자동으로 넣으면 기반 설정이 길어진다). Histoire는 Vue 전용
  {
    key: 'component_docs',
    label: '컴포넌트 문서',
    options: f => (f.frontend === 'Vue' ? ['넣지 않음', 'Storybook', 'Histoire'] : ['넣지 않음', 'Storybook']),
    show: frontChosen
  },
  // BaaS는 백엔드가 없는 프론트엔드 유형만 묻는다 (풀스택·모노레포는 백엔드가 서버를 맡는다, 서버도 그 유형의 값은 버린다)
  { key: 'baas', label: 'BaaS / 간이 서버', options: () => ['Supabase', '목 데이터(MSW)'], show: f => f.project_type === 'frontend' && frontChosen(f) },
  { key: 'backend_framework', label: '백엔드 프레임워크', options: () => ['Spring Boot', 'NestJS'], show: backReady },
  { key: 'db', label: 'DB', options: () => ['PostgreSQL', 'MySQL', 'MongoDB'], show: f => backReady(f) && !!f.backend_framework },
  // ORM은 백엔드 프레임워크 언어에 맞는 것만
  {
    key: 'orm',
    label: 'ORM / 데이터 접근',
    options: ormOptions,
    // ORM은 DB를 고른 뒤에, 고를 것이 있을 때만 (Spring Boot + MongoDB는 서버가 Spring Data MongoDB를 넣는다)
    show: f => backReady(f) && !!f.backend_framework && !!f.db && ormOptions(f).length > 0
  },
  // Java 빌드 도구는 Spring Boot일 때만 (패키지 매니저와 따로)
  { key: 'build_tool', label: 'Java 빌드 도구', options: () => ['Gradle', 'Maven'], show: f => backReady(f) && usesJava(f) }
];

/** 고르지 않으면 제출을 막는 칸: 보이는 고르는 칸 중 기본값('넣지 않음')이 있는 컴포넌트 문서를 뺀 것 (서버 project_setup.missing_required와 같은 규칙) */
export function missingChoices(form: ProjectForm): ChoiceKey[] {
  return CHOICE_FIELDS.filter(field => field.key !== 'component_docs' && field.show(form) && !form[field.key]).map(field => field.key);
}

/** 고르지 않은 칸의 오류 문구 (라벨 끝 글자에 받침이 있으면 '을', 없거나 한글이 아니면 '를') */
export function choiceError(label: string): string {
  const code = label.charCodeAt(label.length - 1) - 0xac00;
  const hasFinal = code >= 0 && code <= 11171 && code % 28 !== 0;
  return `${label}${hasFinal ? '을' : '를'} 골라 주세요.`;
}

/** JS/TS 패키지 매니저 */
export const PACKAGE_MANAGERS = ['pnpm', 'npm', 'bun', 'yarn'];

/** 패키지 매니저 칸을 보일지: JS/TS 프레임워크(화면 프레임워크나 NestJS)를 고른 뒤에만 묻는다 (Spring Boot 백엔드만이면 묻지 않음) */
export function showPackageManager(form: ProjectForm): boolean {
  return frontChosen(form) || (backReady(form) && form.backend_framework === 'NestJS');
}

/** 함께 넣는 도구마다 왜 넣는지 (양식에 한 줄씩 보인다) */
export const TOOL_REASONS: Record<string, string> = {
  Vitest: '함수·컴포넌트를 빠르게 검사하는 단위 테스트',
  Playwright: '실제 브라우저로 화면 흐름을 검사하는 E2E 테스트(CI에서 실행)',
  MSW: '백엔드 없이 가짜 API 응답으로 화면을 만들고 테스트',
  Storybook: '컴포넌트를 따로 띄워 보고 문서로 남김',
  Histoire: 'Vue 컴포넌트를 따로 띄워 보고 문서로 남김',
  'Auth.js': 'JS/TS 풀스택의 로그인(소셜 로그인·세션) 처리',
  'Spring Security': 'Spring Boot의 로그인·권한 처리',
  'JUnit 5': 'Java 코드의 단위·통합 테스트',
  'Spring Web': 'REST API(컨트롤러)를 만드는 Spring 기본 모듈'
};

/** 고르지 않아도 함께 넣는 호환 도구 (서버 auto_tools와 같은 규칙) */
export function autoTools(form: ProjectForm): string[] {
  const tools: string[] = [];
  const front = hasFront(form.project_type) ? form.frontend : undefined;
  const back = hasBack(form.project_type) ? form.backend_framework : undefined;
  if (front) {
    tools.push('Vitest', 'Playwright');
    if (form.component_docs === 'Storybook' || form.component_docs === 'Histoire') tools.push(form.component_docs);
    if (form.baas === '목 데이터(MSW)') tools.push('MSW');
  }
  if (back === 'Spring Boot') tools.push('Spring Security', 'JUnit 5', 'Spring Web');
  else if ((form.project_type === 'fullstack' || form.project_type === 'monorepo') && (front === 'Next.js' || back === 'NestJS')) tools.push('Auth.js');
  return tools;
}

/** 유형이 바뀌어 보이지 않게 된 칸의 값을 지운다 (보내는 값과 화면을 맞춘다) */
export function visibleOnly(form: ProjectForm): ProjectForm {
  const next: ProjectForm = { ...form };
  for (const field of CHOICE_FIELDS) {
    const value = next[field.key];
    if (!field.show(next) || (value && !field.options(next).includes(value))) delete next[field.key];
  }
  // 백엔드 프레임워크 칸이 보이면 Spring Boot를 기본으로 고른다 (대표 결정), 빌드 도구는 Gradle (서버 기본값과 같다)
  if (backReady(next) && !next.backend_framework) next.backend_framework = 'Spring Boot';
  if (backReady(next) && usesJava(next) && !next.build_tool) next.build_tool = 'Gradle';
  // 컴포넌트 문서는 넣지 않음이 기본이다
  if (frontChosen(next) && !next.component_docs) next.component_docs = '넣지 않음';
  if (!PACKAGE_MANAGERS.includes(next.package_manager)) next.package_manager = 'npm';
  // 백엔드는 화면이 없어 화면 대상·디자인 레퍼런스를 쓰지 않는다
  if (next.project_type === 'backend') {
    next.target = 'responsive';
    next.design_refs = '';
  }
  return next;
}

export const EMPTY_PROJECT: ProjectForm = {
  overview: '',
  stack: [],
  package_manager: 'npm',
  features: '',
  design_refs: '',
  apis: '',
  project_type: 'frontend',
  target: 'responsive'
};
