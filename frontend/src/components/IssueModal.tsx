import { useEffect, useRef, useState } from 'react';
import { useModalFocus } from '../hooks/useModalFocus';
import { api, PRIORITIES, type IssuePriority, type ProjectForm, type RepoInfo } from '../services/api';
import { NewProjectFields } from './NewProjectFields';
import { ProjectRegisterForm, type ProjectDraft } from './ProjectRegisterForm';
import { EMPTY_PROJECT, missingChoices } from '../services/projectForm';

interface IssueModalProps {
  isOpen: boolean;
  onClose: () => void;
}

// 등록 창의 탭: 기존 저장소에 이슈 등록 / 저장소를 새로 만드는 레파지토리 등록
const KINDS = [
  { id: 'issue', label: '이슈' },
  { id: 'project', label: '레파지토리' }
] as const;
const EMPTY_DRAFT: ProjectDraft = { name: '', isPrivate: false, project: EMPTY_PROJECT, extraStack: '' };
type Kind = (typeof KINDS)[number]['id'];

export function IssueModal({ isOpen, onClose }: IssueModalProps) {
  const [kind, setKind] = useState<Kind>('issue');
  const tabRefs = useRef<Record<Kind, HTMLButtonElement | null>>({ issue: null, project: null });
  // null이면 아직 읽는 중
  const [loadedRepos, setRepos] = useState<RepoInfo[] | null>(null);
  const repos = loadedRepos ?? [];
  const [projectDraft, setProjectDraft] = useState(EMPTY_DRAFT);
  const [repo, setRepo] = useState('');
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [priority, setPriority] = useState<IssuePriority>('보통');
  const [project, setProject] = useState<ProjectForm>(EMPTY_PROJECT);
  const [extraStack, setExtraStack] = useState('');
  const [showChoiceErrors, setShowChoiceErrors] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [repoError, setRepoError] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  // 모달이 열릴 때마다 저장소 목록을 다시 가져와 추가·삭제를 즉시 반영한다
  useEffect(() => {
    if (!isOpen) return;

    api.getRepos().then(list => {
      setRepoError(null);
      // 프로필 저장소(계정명/계정명)는 목록에서 제외한다
      const filtered = list.filter(r => r.full_name !== `${r.name}/${r.name}`);
      setRepos(filtered);
      // 저장된 선택이 여전히 유효하면 유지, 목록에 없으면 첫 항목으로 초기화
      setRepo(prev => (prev && filtered.some(r => r.full_name === prev) ? prev : filtered[0]?.full_name ?? ''));
    }).catch(err => {
      // 불러오기에 실패하면 "불러오는 중"으로 영원히 남지 않도록 사유를 알린다
      console.error('저장소 목록 로딩 실패:', err);
      setRepoError('저장소 목록을 불러오지 못했습니다. 닫았다가 다시 열어 주세요.');
    });
  }, [isOpen]);

  // 닫을 때 지난 등록 실패 안내를 지운다 (다시 열었을 때 남아 있지 않게. 적던 값은 남긴다)
  useEffect(() => {
    if (isOpen) return () => setError(null);
  }, [isOpen]);

  // 포커스 이동·가두기·Escape·복귀는 공용 훅이 맡는다
  useModalFocus(isOpen, dialogRef, onClose);

  if (!isOpen) return null;

  // 탭 키보드 이동 (WAI-ARIA 탭 패턴: 좌우 화살표·Home·End로 옮기고 바로 선택)
  const onTabKey = (e: React.KeyboardEvent) => {
    const idx = KINDS.findIndex(k => k.id === kind);
    const next =
      e.key === 'ArrowRight' ? (idx + 1) % KINDS.length
      : e.key === 'ArrowLeft' ? (idx - 1 + KINDS.length) % KINDS.length
      : e.key === 'Home' ? 0
      : e.key === 'End' ? KINDS.length - 1
      : -1;
    if (next < 0) return;
    e.preventDefault();
    setKind(KINDS[next].id);
    tabRefs.current[KINDS[next].id]?.focus();
  };

  // 대시보드가 아직 모르는 저장소면 첫 이슈와 함께 프로젝트 설정 양식을 받는다
  const isNewRepo = repos.find(r => r.full_name === repo)?.known === false;

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!repo || !title.trim()) return;
    // 처음 보는 저장소의 양식에 고르지 않은 필수 칸이 있으면 오류를 보이고 첫 오류 칸으로 초점을 옮긴다
    const missing = isNewRepo ? missingChoices(project) : [];
    if (missing.length > 0) {
      setShowChoiceErrors(true);
      e.currentTarget.querySelector<HTMLInputElement>(`input[name="project-${missing[0]}"]`)?.focus();
      return;
    }

    setIsSubmitting(true);
    setError(null);
    try {
      // 선택한 저장소에 이슈를 생성한다 (백엔드 프록시 경유)
      // 기타 스택은 쉼표로 나눠 체크한 스택 뒤에 붙인다
      const extra = extraStack.split(',').map(v => v.trim()).filter(Boolean);
      if (isNewRepo) {
        await api.createIssue(repo, title.trim(), description, priority, { ...project, stack: [...project.stack, ...extra] });
      } else {
        await api.createIssue(repo, title.trim(), description, priority);
      }

      // 성공 시 폼 초기화 및 닫기
      setRepo('');
      setTitle('');
      setDescription('');
      setPriority('보통');
      setProject(EMPTY_PROJECT);
      setExtraStack('');
      setShowChoiceErrors(false);
      // 대시보드(칸반 보드, 현황판)가 즉시 갱신되도록 변경 이벤트 발생
      window.dispatchEvent(new Event('issues-changed'));
      onClose();
    } catch (err) {
      // 실패 사유를 사용자에게 보여준다 (조용히 실패하지 않도록)
      console.error('이슈 등록 실패:', err);
      setError(err instanceof Error ? err.message : '이슈 등록에 실패했습니다.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div
      ref={dialogRef}
      className="fixed inset-0 z-50 flex items-center justify-center"
      role="dialog"
      aria-modal="true"
      aria-labelledby="issue-modal-title"
    >
      {/* 배경 오버레이 */}
      <div
        className="absolute inset-0 bg-black/85"
        onClick={onClose}
        aria-hidden="true"
      />

      {/* 모달 내용 */}
      {/* 프로젝트 설정 양식이 붙으면 길어지므로 화면 높이를 넘으면 창 안에서 스크롤한다 */}
      <div className="relative w-full max-w-lg mx-4 max-h-[90vh] overflow-y-auto border-2 border-crt-line bg-screen shadow-lg">
        {/* 헤더 */}
        <div className="flex items-center justify-between px-4 py-2 border-b-2 border-crt-line">
          <h2 id="issue-modal-title" className="text-lg font-semibold text-crt-fg">
            등록
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="flex items-center justify-center w-8 h-8 text-crt-dim hover:text-crt-fg transition-colors"
            aria-label="닫기"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2">
              <line x1="4" y1="4" x2="12" y2="12" />
              <line x1="12" y1="4" x2="4" y2="12" />
            </svg>
          </button>
        </div>

        {/* 탭: 이슈 / 레파지토리 (가로를 반씩 나눈다. 선택된 탭은 대시보드 탭과 같은 bg-crt-fg/20) */}
        <div role="tablist" aria-label="등록 종류" className="grid grid-cols-2 border-b-2 border-crt-line" onKeyDown={onTabKey}>
          {KINDS.map(k => (
            <button
              key={k.id}
              ref={el => {
                tabRefs.current[k.id] = el;
              }}
              type="button"
              role="tab"
              id={`register-tab-${k.id}`}
              aria-selected={kind === k.id}
              aria-controls={`register-panel-${k.id}`}
              tabIndex={kind === k.id ? 0 : -1}
              onClick={() => setKind(k.id)}
              className={`min-h-[44px] text-sm font-semibold transition-colors ${
                kind === k.id ? 'bg-crt-fg/20 text-crt-fg' : 'text-crt-dim hover:text-crt-fg'
              }`}
            >
              {k.label}
            </button>
          ))}
        </div>

        {kind === 'project' ? (
          <div role="tabpanel" id="register-panel-project" aria-labelledby="register-tab-project">
            <ProjectRegisterForm
              draft={projectDraft}
              onDraftChange={setProjectDraft}
              onCancel={onClose}
              onCreated={() => {
                setProjectDraft(EMPTY_DRAFT);
                onClose();
              }}
            />
          </div>
        ) : (
        <div role="tabpanel" id="register-panel-issue" aria-labelledby="register-tab-issue">
        {/* 폼: 저장소 - 제목 - 내용 - 중요도 순 */}
        <form onSubmit={handleSubmit} className="p-4 space-y-4">
          <div>
            <label htmlFor="issue-repo" className="block text-sm text-crt-dim mb-1">
              저장소
            </label>
            <div className="relative">
              <select
                id="issue-repo"
                value={repo}
                onChange={(e) => setRepo(e.target.value)}
                className="w-full px-3 py-2 pr-10 border-2 border-crt-line bg-screen text-crt-fg focus:border-crt-fg appearance-none"
                required
                aria-describedby={repoError ? 'issue-repo-error' : undefined}
              >
                {repos.length === 0 && <option value="">{repoError ? '불러오기 실패' : loadedRepos ? '저장소가 없습니다' : '저장소를 불러오는 중...'}</option>}
                {repos.map((r) => (
                  <option key={r.full_name} value={r.full_name}>
                    {r.name}
                  </option>
                ))}
              </select>
              <span className="absolute right-3 top-1/2 -translate-y-1/2 text-crt-dim pointer-events-none">
                ▼
              </span>
            </div>
          </div>

          {repoError && (
            <p id="issue-repo-error" role="alert" className="px-3 py-2 border-2 border-crt-line text-crt-fg text-sm">
              {repoError}
            </p>
          )}

          <div>
            <label htmlFor="issue-title" className="block text-sm text-crt-dim mb-1">
              제목
            </label>
            <input
              id="issue-title"
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full px-3 py-2 border-2 border-crt-line bg-screen text-crt-fg focus:border-crt-fg"
              placeholder="이슈 제목을 입력하세요"
              required
            />
          </div>

          <div>
            <label htmlFor="issue-description" className="block text-sm text-crt-dim mb-1">
              내용
            </label>
            <textarea
              id="issue-description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={4}
              className="w-full px-3 py-2 border-2 border-crt-line bg-screen text-crt-fg focus:border-crt-fg"
              placeholder="이슈 내용을 입력하세요"
            />
          </div>

          <div>
            <span id="issue-priority-label" className="block text-sm text-crt-dim mb-1">중요도</span>
            {/* 높음은 대기 줄 맨 앞에 서서 진행 중인 개발 다음으로 시작한다(도중에 멈추지는 않음). 기본은 보통이라 급한 일은 직접 골라야 한다 */}
            <p id="issue-priority-help" className="text-xs text-crt-dim mb-2">
              장애·보안처럼 급한 일은 높음: 진행 중인 개발이 끝나면 가장 먼저 시작해요.
            </p>
            <div className="flex gap-2" role="group" aria-labelledby="issue-priority-label" aria-describedby="issue-priority-help">
              {PRIORITIES.map((p) => (
                <button
                  key={p}
                  type="button"
                  onClick={() => setPriority(p)}
                  aria-pressed={priority === p}
                  className={`flex-1 px-3 py-2 border-2 transition-colors ${
                    priority === p
                      ? 'border-crt-fg bg-crt-fg/20 text-crt-fg'
                      : 'border-crt-line text-crt-dim hover:border-crt-fg'
                  }`}
                >
                  {p}
                </button>
              ))}
            </div>
          </div>

          {isNewRepo && (
            <NewProjectFields value={project} onChange={setProject} extraStack={extraStack} onExtraStackChange={setExtraStack} showErrors={showChoiceErrors} />
          )}

          {error && (
            <p role="alert" className="px-3 py-2 border-2 border-crt-line text-crt-fg text-sm">
              {error}
            </p>
          )}

          <div className="flex gap-2">
            <button
              type="button"
              onClick={onClose}
              className="flex-1 px-4 py-2 border-2 border-crt-line text-crt-fg hover:bg-crt-line/10 transition-colors"
            >
              취소
            </button>
            <button
              type="submit"
              disabled={isSubmitting || !repo || !title.trim()}
              className="flex-1 px-4 py-2 bg-crt-fg/20 border-2 border-crt-line text-crt-fg font-semibold hover:bg-crt-fg/30 transition-colors disabled:opacity-50"
            >
              {isSubmitting ? '등록 중...' : '등록'}
            </button>
          </div>
        </form>
        </div>
        )}
      </div>
    </div>
  );
}
