import type { ProjectForm } from '../services/api';
import { CHOICE_FIELDS, PACKAGE_MANAGERS, PROJECT_TYPES, TARGETS, TOOL_REASONS, autoTools, choiceError, missingChoices, showPackageManager, visibleOnly } from '../services/projectForm';

const inputClass = 'w-full px-3 py-2 border-2 border-crt-line bg-screen text-crt-fg focus:border-crt-fg';
const radioLabel = 'flex items-center gap-2 min-h-[32px] text-sm cursor-pointer';
const radioClass = 'w-4 h-4 accent-[var(--crt-fg)]';

interface NewProjectFieldsProps {
  value: ProjectForm;
  onChange: (next: ProjectForm) => void;
  /** 목록에 없는 스택 (쉼표로 구분, 제출할 때 stack에 합친다) */
  extraStack: string;
  onExtraStackChange: (next: string) => void;
  /** existing: 처음 보는 기존 저장소의 첫 이슈와 함께, create: 레파지토리 탭에서 저장소를 새로 만들 때 */
  mode?: 'existing' | 'create';
  /** 제출에 실패한 뒤 true: 고르지 않은 필수 칸마다 오류를 보인다 */
  showErrors?: boolean;
}

/** 레파지토리 양식 (처음 보는 저장소의 첫 이슈, 레파지토리 탭). 유형에 맞는 스택 칸만 보이고, 이 값으로 그 저장소의 AGENTS.md를 만든다 */
export function NewProjectFields({ value, onChange, extraStack, onExtraStackChange, mode = 'existing', showErrors = false }: NewProjectFieldsProps) {
  // 값을 바꿀 때마다 보이지 않게 된 칸은 지운다 (유형을 바꾸면 맞지 않는 스택이 남지 않게)
  const set = <K extends keyof ProjectForm>(key: K, v: ProjectForm[K]) => onChange(visibleOnly({ ...value, [key]: v }));
  const tools = autoTools(value);
  const fields = CHOICE_FIELDS.filter(field => field.show(value));
  // 오류는 고르면 바로 사라지도록 매번 다시 계산한다 (제출 막기는 부모 양식이 같은 missingChoices로 한다)
  const missing = showErrors ? missingChoices(value) : [];
  const renderChoice = (field: (typeof CHOICE_FIELDS)[number]) => {
    const invalid = missing.includes(field.key);
    const errorId = `project-${field.key}-error`;
    return (
      <fieldset key={field.key} aria-describedby={invalid ? errorId : undefined}>
        <legend className="text-sm text-crt-dim mb-1">{field.label}</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {field.options(value).map(option => (
            <label key={option} className={radioLabel}>
              <input
                type="radio"
                name={`project-${field.key}`}
                checked={value[field.key] === option}
                onChange={() => set(field.key, option)}
                aria-invalid={invalid ? true : undefined}
                className={radioClass}
              />
              {option}
            </label>
          ))}
        </div>
        {/* 저장소 이름 오류와 같은 모양으로, fieldset 설명으로 연결해 그룹에 들어가면 함께 읽힌다 */}
        {invalid && (
          <p id={errorId} className="mt-1 text-sm text-crt-fg">
            {choiceError(field.label)}
          </p>
        )}
      </fieldset>
    );
  };

  return (
    <fieldset className="space-y-4 border-2 border-crt-line p-3">
      <legend className="px-1 text-sm text-crt-fg">레파지토리 설정</legend>
      {/* 레파지토리 탭은 설명 없이 바로 칸을 보여 준다(대표 결정). 이슈 탭에서 처음 보는 저장소일 때만 무엇이 먼저 진행되는지 알린다 */}
      {mode === 'existing' && (
        <p id="new-project-help" className="text-xs text-crt-dim leading-relaxed">
          처음 보는 저장소입니다. 아래 내용으로 이 저장소의 AGENTS.md를 만들고 프로젝트 문서 작성(규칙 문답 → 전체 작업 계획 → 기본 문서)을 먼저 진행한 뒤, 이 이슈를 자동으로 시작합니다. 저장소에 AGENTS.md가 이미 있으면 그 파일을 그대로 씁니다.
        </p>
      )}

      <div>
        <label htmlFor="project-overview" className="block text-sm text-crt-dim mb-1">서비스 개요</label>
        <textarea
          id="project-overview"
          rows={2}
          value={value.overview}
          onChange={e => set('overview', e.target.value)}
          className={inputClass}
          placeholder="예: 옛 비디오 대여점 스타일의 영화 OTT 서비스"
        />
      </div>

      <fieldset>
        <legend className="text-sm text-crt-dim mb-1">프로젝트 유형</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {PROJECT_TYPES.map(t => (
            <label key={t.id} className={radioLabel}>
              <input type="radio" name="project-type" checked={value.project_type === t.id} onChange={() => set('project_type', t.id)} className={radioClass} />
              {t.label}
            </label>
          ))}
        </div>
      </fieldset>

      {/* 모노레포는 유형 바로 다음에 모노레포 도구를 묻는다 */}
      {fields.filter(field => field.key === 'monorepo_tool').map(renderChoice)}

      {/* 화면이 없는 백엔드는 화면 대상을 묻지 않는다 */}
      {value.project_type !== 'backend' && (
        <fieldset>
          <legend className="text-sm text-crt-dim mb-1">화면 대상</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {TARGETS.map(t => (
              <label key={t.id} className={radioLabel}>
                <input type="radio" name="project-target" checked={value.target === t.id} onChange={() => set('target', t.id)} className={radioClass} />
                {t.label}
              </label>
            ))}
          </div>
        </fieldset>
      )}

      {fields.filter(field => field.key !== 'monorepo_tool').map(renderChoice)}

      {/* Spring Boot 백엔드만이면 JS/TS 코드가 없어 패키지 매니저를 묻지 않는다 */}
      {showPackageManager(value) && (
        <fieldset>
          <legend className="text-sm text-crt-dim mb-1">패키지 매니저</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {PACKAGE_MANAGERS.map(pm => (
              <label key={pm} className={radioLabel}>
                <input type="radio" name="project-package-manager" checked={value.package_manager === pm} onChange={() => set('package_manager', pm)} className={radioClass} />
                {pm}
              </label>
            ))}
          </div>
        </fieldset>
      )}

      {/* 고르지 않아도 함께 넣는 호환 도구 (서버도 같은 규칙으로 더한다). 제목 하나 아래 도구마다 이유를 한 줄씩 */}
      {tools.length > 0 && (
        <div>
          <p id="project-tools-title" className="text-sm text-crt-dim mb-1">함께 넣는 도구</p>
          {/* list-none이면 Safari가 목록 역할을 지우므로 role="list"를 밝힌다 */}
          <ul role="list" aria-labelledby="project-tools-title" className="space-y-0.5 text-xs text-crt-dim">
            {tools.map(tool => (
              <li key={tool}>
                {/* 도구 이름은 굵게, 이름 중간에서 줄이 바뀌지 않게 */}
                <span aria-hidden="true">- </span>
                <strong className="font-semibold text-crt-fg whitespace-nowrap">{tool}</strong>: {TOOL_REASONS[tool]}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div>
        <label htmlFor="project-extra-stack" className="block text-sm text-crt-dim mb-1">기타 스택 (쉼표로 구분)</label>
        <input
          id="project-extra-stack"
          type="text"
          value={extraStack}
          onChange={e => onExtraStackChange(e.target.value)}
          className={inputClass}
          placeholder="예: Three.js, GSAP"
        />
      </div>


      <div>
        <label htmlFor="project-features" className="block text-sm text-crt-dim mb-1">주요 기능 (한 줄에 하나)</label>
        <textarea
          id="project-features"
          rows={3}
          value={value.features}
          onChange={e => set('features', e.target.value)}
          className={inputClass}
          placeholder={'예: 작품 탐색\n검색'}
        />
      </div>

      {/* 화면이 없는 백엔드는 디자인 레퍼런스를 묻지 않는다 */}
      {value.project_type !== 'backend' && (
        <div>
          <label htmlFor="project-design-refs" className="block text-sm text-crt-dim mb-1">디자인 레퍼런스 (한 줄에 하나, 주소나 설명)</label>
          <textarea
            id="project-design-refs"
            rows={2}
            value={value.design_refs}
            onChange={e => set('design_refs', e.target.value)}
            className={inputClass}
            placeholder="예: https://example.com"
          />
        </div>
      )}

      <div>
        <label htmlFor="project-apis" className="block text-sm text-crt-dim mb-1">외부 API (한 줄에 하나, 이름과 문서 주소)</label>
        <textarea
          id="project-apis"
          rows={2}
          value={value.apis}
          onChange={e => set('apis', e.target.value)}
          aria-describedby="project-apis-hint"
          className={inputClass}
          placeholder="예: TMDB https://developer.themoviedb.org"
        />
        {/* 양식 값은 공개 저장소의 이슈·AGENTS.md에 남으므로 키는 받지 않는다 (서버도 키처럼 보이는 값을 지운다) */}
        <p id="project-apis-hint" className="mt-1 text-xs text-crt-dim">
          API 키는 적지 마세요. 코드는 환경변수로 읽고, 실제 키는 배포처나 GitHub Secrets에 직접 넣습니다.
        </p>
      </div>
    </fieldset>
  );
}
