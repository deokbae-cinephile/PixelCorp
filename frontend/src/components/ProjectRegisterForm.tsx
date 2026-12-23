import { useRef, useState } from 'react';
import { api, type ProjectForm } from '../services/api';
import { missingChoices } from '../services/projectForm';
import { NewProjectFields } from './NewProjectFields';

const inputClass = 'w-full px-3 py-2 border-2 border-crt-line bg-screen text-crt-fg focus:border-crt-fg';
// GitHub 저장소 이름 규칙 (서버와 같다: 영문·숫자·.-_ 100자 이하)
const REPO_NAME = /^[A-Za-z0-9._-]{1,100}$/;

/** 적던 값. 등록 창이 들고 있어 탭을 오가거나 창을 닫아도 남는다 */
export interface ProjectDraft {
  name: string;
  isPrivate: boolean;
  project: ProjectForm;
  extraStack: string;
}

interface ProjectRegisterFormProps {
  draft: ProjectDraft;
  onDraftChange: (next: ProjectDraft) => void;
  onCancel: () => void;
  /** 등록에 성공하면 (만든 저장소 이름) */
  onCreated: (repo: string) => void;
}

/** 등록 창의 레파지토리 탭: 저장소를 새로 만들고, 양식으로 AGENTS.md를 만든 뒤 문서·디자인 기준·개발까지 서버가 자동으로 진행한다 */
export function ProjectRegisterForm({ draft, onDraftChange, onCancel, onCreated }: ProjectRegisterFormProps) {
  const { name, isPrivate, project, extraStack } = draft;
  const set = (changed: Partial<ProjectDraft>) => onDraftChange({ ...draft, ...changed });
  const [nameError, setNameError] = useState<string | null>(null);
  const [showChoiceErrors, setShowChoiceErrors] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const nameRef = useRef<HTMLInputElement>(null);

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const trimmed = name.trim();
    // 이름이 규칙에 맞지 않으면 그 칸으로 초점을 옮기고 사유를 연결한다
    if (!REPO_NAME.test(trimmed) || trimmed === '.' || trimmed === '..') {
      setNameError('영문·숫자·마침표(.)·하이픈(-)·밑줄(_)만, 100자 이하로 적어 주세요.');
      nameRef.current?.focus();
      return;
    }
    setNameError(null);
    // 고르지 않은 필수 칸이 있으면 칸마다 오류를 보이고 첫 오류 칸의 첫 보기로 초점을 옮긴다 (서버도 422로 막는다)
    const missing = missingChoices(project);
    if (missing.length > 0) {
      setShowChoiceErrors(true);
      e.currentTarget.querySelector<HTMLInputElement>(`input[name="project-${missing[0]}"]`)?.focus();
      return;
    }
    setError(null);
    setIsSubmitting(true);
    try {
      // 기타 스택은 쉼표로 나눠 체크한 스택 뒤에 붙인다
      const extra = extraStack.split(',').map(v => v.trim()).filter(Boolean);
      const created = await api.createProject(trimmed, isPrivate, { ...project, stack: [...project.stack, ...extra] });
      window.dispatchEvent(new Event('issues-changed'));
      onCreated(created.repo);
    } catch (err) {
      setError(err instanceof Error ? err.message : '프로젝트를 만들지 못했습니다.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="p-4 space-y-4" noValidate>
      <div>
        <label htmlFor="project-name" className="block text-sm text-crt-dim mb-1">저장소 이름</label>
        <input
          ref={nameRef}
          id="project-name"
          type="text"
          value={name}
          onChange={e => set({ name: e.target.value })}
          className={inputClass}
          placeholder="예: movie-house"
          autoComplete="off"
          required
          aria-invalid={nameError ? true : undefined}
          aria-describedby={nameError ? 'project-name-error' : undefined}
        />
        {nameError && (
          <p id="project-name-error" className="mt-1 text-sm text-crt-fg">
            {nameError}
          </p>
        )}
      </div>

      <fieldset>
        <legend className="text-sm text-crt-dim mb-1">공개 여부</legend>
        <div className="flex gap-4">
          {[
            { value: false, label: '공개 (권장)' },
            { value: true, label: '비공개' }
          ].map(opt => (
            <label key={opt.label} className="flex items-center gap-2 min-h-[32px] text-sm cursor-pointer">
              <input
                type="radio"
                name="project-visibility"
                checked={isPrivate === opt.value}
                onChange={() => set({ isPrivate: opt.value })}
                className="w-4 h-4 accent-[var(--crt-fg)]"
              />
              {opt.label}
            </label>
          ))}
        </div>
        {/* 무료 요금제에서는 비공개 저장소의 Actions 시간이 제한되고 GitHub Pages 배포가 되지 않는다 */}
        <p className="mt-1 text-xs text-crt-dim">비공개는 GitHub Actions가 월 2,000분으로 제한되고, 나중에 무료 배포(GitHub Pages)를 할 수 없습니다.</p>
      </fieldset>

      <NewProjectFields value={project} onChange={next => set({ project: next })} extraStack={extraStack} onExtraStackChange={next => set({ extraStack: next })} mode="create" showErrors={showChoiceErrors} />

      {error && (
        <p role="alert" className="px-3 py-2 border-2 border-crt-line text-crt-fg text-sm">
          {error}
        </p>
      )}

      <div className="flex gap-2">
        <button
          type="button"
          onClick={onCancel}
          className="flex-1 px-4 py-2 border-2 border-crt-line text-crt-fg hover:bg-crt-line/10 transition-colors"
        >
          취소
        </button>
        <button
          type="submit"
          disabled={isSubmitting || !name.trim()}
          className="flex-1 px-4 py-2 bg-crt-fg/20 border-2 border-crt-line text-crt-fg font-semibold hover:bg-crt-fg/30 transition-colors disabled:opacity-50"
        >
          {isSubmitting ? '만드는 중...' : '레파지토리 만들기'}
        </button>
      </div>
    </form>
  );
}
