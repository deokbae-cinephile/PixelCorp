import { useState, useEffect, type Dispatch, type SetStateAction } from 'react';
import { createPortal } from 'react-dom';
import { DragDropProvider, DragOverlay, useDraggable, useDroppable } from '@dnd-kit/react';
import { api, type ApiIssue, type IssuePriority } from '../services/api';
import { IssueDetailModal } from './IssueDetailModal';
import { stageAnchor } from '../services/format';
import { displayRepo, issueAnchor, issueRef, stripBackticks } from '../services/format';
import { BOARD_STAGES, boardStage, byQueueOrder, STAGE_NAMES } from '../services/stages';

// 이슈 번호는 저장소마다 겹치므로 저장소+번호를 고유 키로 쓴다
const issueKey = (issue: ApiIssue) => `${issue.repo}#${issue.id}`;

type Issue = ApiIssue;

// 중요도 배지: 높음·보통·낮음 모두 프라이머리 색 하나로 두고 글자로 구분한다 (v4.0.0 대표 결정)
const PRIORITY_BADGE = 'border border-crt-line text-crt-fg';

// 카드 윗부분(번호·중요도 배지·제목·저장소): 드래그로 잡는 영역이자 드래그 중 미리보기에도 쓴다
function CardSummary({ issue, saving = false }: { issue: Issue; saving?: boolean }) {
  return (
    <>
      <div className="flex items-start justify-between mb-2">
        <span className="text-xs font-mono text-crt-dim">{issueRef(issue.repo, issue.id)}</span>
        <span className="flex items-center gap-1">
          {/* 서버가 스스로 넘기지 못해 대표가 봐야 하는 이슈 (사유는 상세보기의 진행 기록에 있다) */}
          {issue.stopped && issue.stage !== 'closed' && (
            <span className="text-xs px-2 py-1 border border-red-400 text-red-400">멈춤</span>
          )}
          {/* 개발 칸 안에서 PR을 올려 서버가 CI·리뷰를 지켜보는 중 (옛 QA 단계) */}
          {issue.stage === 'qa' && <span className="text-xs px-2 py-1 border border-crt-line text-crt-dim">PR 감시</span>}
          {issue.priority && <span className={`text-xs px-2 py-1 ${PRIORITY_BADGE}`}>{issue.priority}</span>}
        </span>
      </div>
      <h4 className="text-sm font-medium">{stripBackticks(issue.title)}</h4>
      {/* 단계·중요도 저장 요청이 끝나기 전까지 표시 */}
      {saving && <p role="status" className="text-xs text-crt-dim mt-1 animate-pulse">저장 중...</p>}
      {issue.repo && (
        <p className="text-xs text-crt-dim mt-1 truncate" title={issue.repo}>
          {displayRepo(issue.repo)}
        </p>
      )}
    </>
  );
}

interface ColumnProps {
  id: string;
  name: string;
  count: number;
  children: React.ReactNode;
}

// 단계 칸: 카드를 놓을 수 있는 영역 (마우스·터치·키보드 공통)
function Column({ id, name, count, children }: ColumnProps) {
  const { ref, isDropTarget } = useDroppable({ id });
  return (
    <div
      ref={ref}
      // 현황판에서 누르면 이 칸으로 스크롤·초점 이동한다 (초점을 받을 수 있게 tabIndex -1)
      id={stageAnchor(id)}
      tabIndex={-1}
      className={`flex flex-col transition-colors ${isDropTarget ? 'bg-crt-line/20 border-2 border-crt-fg' : ''}`}
      data-stage={id}
    >
      <div className="flex items-center justify-between mb-4 pb-2 border-b-2 border-crt-line">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-base">{name}</span>
        </div>
        <span className="text-crt-dim text-sm">{count === 0 ? '-' : count}</span>
      </div>
      <div className="flex-1" data-stage={id}>
        {count === 0 ? (
          <div className="text-center text-crt-dim py-8">
            <p>이슈가 없습니다</p>
          </div>
        ) : (
          children
        )}
      </div>
    </div>
  );
}

interface CardProps {
  issue: Issue;
  saving: boolean;
  onOpen: () => void;
}

// 이슈 카드: 윗부분을 잡고 끌어 옮기고, 아래 "상세보기" 버튼으로 상세 창(중요도 변경)을 연다
function Card({ issue, saving, onOpen }: CardProps) {
  const { ref, handleRef, isDragging } = useDraggable({ id: issueKey(issue) });
  return (
    <div
      ref={ref}
      // 비서 알림에서 이 카드로 이동할 수 있게 id를 두고, 이동하면 초점을 받는다
      id={issueAnchor(issue.repo, issue.id)}
      tabIndex={-1}
      className={`p-3 mb-2 transition-all border border-crt-line ${isDragging ? 'opacity-30' : 'hover:bg-crt-line/10'}`}
      role="group"
      aria-label={`이슈 ${issueRef(issue.repo, issue.id)}: ${issue.title}`}
    >
      {/* 이 영역을 잡고 끈다 (터치는 길게 눌러 시작). 손잡이는 누르면 바로 끌기가 시작돼 클릭이 먹히지 않으므로 상세는 아래 버튼으로 연다 */}
      {/* data-no-pull: 카드를 끄는 손가락 움직임이 당겨서 새로고침으로 넘어가지 않게 한다 */}
      <div ref={handleRef} data-no-pull className="cursor-grab touch-manipulation">
        <CardSummary issue={issue} saving={saving} />
      </div>
      <button
        type="button"
        onClick={onOpen}
        className="mt-2 w-full min-h-[36px] px-2 text-xs text-crt-dim border border-crt-line hover:text-crt-fg"
        aria-label={`이슈 ${issueRef(issue.repo, issue.id)} 상세 열기`}
      >
        상세보기
      </button>
    </div>
  );
}

interface StageBoardProps {
  issues: Issue[];
  setIssues: Dispatch<SetStateAction<Issue[]>>;
  onIssueClick?: (issue: Issue) => void;
}

export function StageBoard({ issues, setIssues, onIssueClick }: StageBoardProps) {
  // 상세 창에 보여 줄 이슈 키 (목록이 갱신돼도 최신 값을 보이도록 키로 보관)
  const [openKey, setOpenKey] = useState<string | null>(null);
  // 저장 요청이 진행 중인 이슈 (카드에 "저장 중"을 보여 준다)
  const [savingKeys, setSavingKeys] = useState<Set<string>>(new Set());
  const markSaving = (key: string, on: boolean) =>
    setSavingKeys(prev => {
      const next = new Set(prev);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });
  const [feedback, setFeedback] = useState<{ type: 'success' | 'error'; message: string } | null>(null);

  // 토스트 자동 제거: 메시지가 바뀌면 3초 후 사라진다
  useEffect(() => {
    if (!feedback) return;
    const timer = setTimeout(() => setFeedback(null), 3000);
    return () => clearTimeout(timer);
  }, [feedback]);

  // 단계별 이슈 그룹화 (대기 → 기획 → 디자인 → 개발 → 종료, PR 감시 중인 qa는 개발 칸)
  const issuesByStage: Record<string, Issue[]> = Object.fromEntries(BOARD_STAGES.map(stage => [stage, [] as Issue[]]));

  issues.forEach(issue => {
    const stage = boardStage(issue.stage?.toLowerCase() || 'pending');
    if (issuesByStage[stage]) {
      issuesByStage[stage].push(issue);
    } else {
      issuesByStage.pending.push(issue);
    }
  });

  // 칸 안의 순서는 서버가 줄 세우는 순서와 같다: 중요도 높음이 맨 위, 그 밖에는 먼저 등록한 순서
  Object.values(issuesByStage).forEach(list => list.sort(byQueueOrder));

  // 칸반 보드 컬럼 (5단계)
  const columns = BOARD_STAGES.map(id => ({ id, name: STAGE_NAMES[id] }));

  // 종료 칸은 저장소별로 묶어 접고 펼 수 있게 한다 (기본은 접힘)
  const closedByRepo = Array.from(
    issuesByStage.closed.reduce((map, issue) => {
      map.set(issue.repo, [...(map.get(issue.repo) ?? []), issue]);
      return map;
    }, new Map<string, Issue[]>())
  );

  // 상세 창에 띄운 이슈 (목록이 갱신돼도 최신 값을 쓰도록 매번 키로 찾는다)
  const openIssue = issues.find(i => issueKey(i) === openKey) ?? null;

  const renderCard = (issue: Issue) => (
    <Card
      key={issueKey(issue)}
      issue={issue}
      saving={savingKeys.has(issueKey(issue))}
      onOpen={() => {
        setOpenKey(issueKey(issue));
        onIssueClick?.(issue);
      }}
    />
  );

  // 단계 이동 (드래그 앤 드롭·선택 상자 공용)
  const moveIssue = async (issue: Issue, newStage: string) => {
    // 같은 칸으로 놓으면 아무것도 하지 않는다 (PR 감시 중인 이슈를 개발 칸에 다시 놓는 경우 포함)
    if (boardStage(issue.stage) === newStage) return;
    const oldStage = issue.stage;

    // 낙관적 업데이트 (optimistic update)
    setIssues(prev => prev.map(i => (issueKey(i) === issueKey(issue) ? { ...i, stage: newStage } : i)));

    markSaving(issueKey(issue), true);
    try {
      // 백엔드에 단계 변경 요청 (라벨 수정 + 에이전트 할당 트리거)
      await api.updateStage(issue.repo, issue.id, newStage);
      setFeedback({ type: 'success', message: `${issueRef(issue.repo, issue.id)}을(를) ${STAGE_NAMES[newStage] ?? newStage}(으)로 이동했습니다.` });
    } catch (error) {
      // 실패 시 원래 단계로 롤백
      setIssues(prev => prev.map(i => (issueKey(i) === issueKey(issue) ? { ...i, stage: oldStage } : i)));
      setFeedback({ type: 'error', message: '단계 변경에 실패했습니다. 다시 시도해주세요.' });
      console.error('단계 변경 실패:', error);
    } finally {
      markSaving(issueKey(issue), false);
    }
  };

  // 멈춘 이슈를 그 칸에서 다시 진행: 같은 단계로 다시 요청하면 서버가 멈춤 표시를 지우고 그 단계를 실행한다 (QA면 PR 감시를 이어 감)
  const resumeIssue = async (issue: Issue) => {
    setIssues(prev => prev.map(i => (issueKey(i) === issueKey(issue) ? { ...i, stopped: false } : i)));
    markSaving(issueKey(issue), true);
    try {
      await api.updateStage(issue.repo, issue.id, issue.stage);
      setFeedback({ type: 'success', message: `${issueRef(issue.repo, issue.id)}을(를) 다시 진행합니다.` });
    } catch (error) {
      setIssues(prev => prev.map(i => (issueKey(i) === issueKey(issue) ? { ...i, stopped: true } : i)));
      setFeedback({ type: 'error', message: '다시 진행하지 못했습니다. 다시 시도해주세요.' });
      console.error('다시 진행 실패:', error);
    } finally {
      markSaving(issueKey(issue), false);
    }
  };

  // 손으로 종료해 멈춘 단계 다음을 시작한다 (서버가 다음 단계 작업 이슈를 만들면 실시간 알림으로 보드가 갱신된다)
  const startNextStage = async (issue: Issue): Promise<boolean> => {
    try {
      await api.startNextStage(issue.repo, issue.id);
      setFeedback({ type: 'success', message: `${issueRef(issue.repo, issue.id)}의 다음 단계를 시작했습니다.` });
      return true;
    } catch (error) {
      setFeedback({ type: 'error', message: '다음 단계를 시작하지 못했습니다. 진행 기록을 확인해 주세요.' });
      console.error('다음 단계 시작 실패:', error);
      return false;
    }
  };

  // 중요도 변경
  const changePriority = async (issue: Issue, priority: IssuePriority) => {
    const oldPriority = issue.priority;
    if (oldPriority === priority) return;

    setIssues(prev => prev.map(i => (issueKey(i) === issueKey(issue) ? { ...i, priority } : i)));

    markSaving(issueKey(issue), true);
    try {
      await api.updatePriority(issue.repo, issue.id, priority);
      setFeedback({ type: 'success', message: `${issueRef(issue.repo, issue.id)}의 중요도를 ${priority}(으)로 바꿨습니다.` });
    } catch (error) {
      setIssues(prev => prev.map(i => (issueKey(i) === issueKey(issue) ? { ...i, priority: oldPriority } : i)));
      setFeedback({ type: 'error', message: '중요도 변경에 실패했습니다. 다시 시도해주세요.' });
      console.error('중요도 변경 실패:', error);
    } finally {
      markSaving(issueKey(issue), false);
    }
  };

  // 드롭 처리: 놓은 칸이 있고 취소(Esc 등)가 아니면 그 단계로 이동
  const handleDragEnd = (event: { canceled: boolean; operation: { source: { id: unknown } | null; target: { id: unknown } | null } }) => {
    if (event.canceled) return;
    const { source, target } = event.operation;
    if (!source || !target) return;
    const issue = issues.find(i => issueKey(i) === source.id);
    if (issue) void moveIssue(issue, String(target.id));
  };

  return (
    <DragDropProvider onDragEnd={handleDragEnd}>
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 h-full" style={{ gap: '40px' }} role="region" aria-label="대시보드">
        {columns.map((column) => (
          <Column key={column.id} id={column.id} name={column.name} count={issuesByStage[column.id].length}>
            {column.id === 'closed'
              ? closedByRepo.map(([repo, list]) => (
                  <details key={repo} className="group mb-2 border border-crt-line">
                    {/* 기본 삼각형 표시를 없애고(list-none) 오른쪽 꺾쇠가 열림 상태에 따라 돌아가게 한다 */}
                    <summary className="px-3 py-2 min-h-[44px] flex items-center justify-between gap-2 cursor-pointer text-sm list-none [&::-webkit-details-marker]:hidden">
                      <span>{displayRepo(repo)} ({list.length})</span>
                      <svg
                        aria-hidden="true"
                        viewBox="0 0 24 24"
                        className="w-4 h-4 shrink-0 text-crt-dim transition-transform group-open:rotate-180 motion-reduce:transition-none"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2"
                      >
                        <path d="M6 9l6 6 6-6" />
                      </svg>
                    </summary>
                    <div className="p-2">{list.map(renderCard)}</div>
                  </details>
                ))
              : issuesByStage[column.id].map(renderCard)}
          </Column>
        ))}

        {/* 드래그 중에는 칸의 스크롤 영역에 잘리지 않도록 별도 층에 카드 미리보기를 그린다 */}
        <DragOverlay>
          {(source) => {
            const issue = issues.find(i => issueKey(i) === source.id);
            return issue ? (
              <div className="p-3 border-2 border-crt-fg bg-screen shadow-lg max-w-xs">
                <CardSummary issue={issue} />
              </div>
            ) : null;
          }}
        </DragOverlay>

        {/* 상세 창과 토스트는 body로 옮겨 그린다 (부모의 transform·overflow에 갇히지 않게) */}
        {createPortal(
          <>
            {/* 이슈 상세 창 (중요도 변경) */}
            <IssueDetailModal
              issue={openIssue}
              stageName={STAGE_NAMES[openIssue?.stage ?? ''] ?? ''}
              onClose={() => setOpenKey(null)}
              onPriorityChange={(issue, priority) => void changePriority(issue, priority)}
              onResume={issue => void resumeIssue(issue)}
              onStartNextStage={startNextStage}
            />

            {/* 피드백 토스트 (3초 후 자동 사라짐): 이슈 등록 버튼과 같은 높이·테두리·배경으로 맞춘다 */}
            {feedback && (
              <div
                className={`fixed left-1/2 -translate-x-1/2 max-w-[calc(100vw-12rem)] h-14 px-4 flex items-center border-2 bg-screen text-crt-fg shadow-lg z-50 ${
                  feedback.type === 'success' ? 'border-crt-line' : 'border-crt-fg'
                }`}
                style={{ bottom: 'calc(1rem + env(safe-area-inset-bottom, 0px))' }}
                role="status"
              >
                <span className="text-sm leading-tight line-clamp-2">{feedback.message}</span>
              </div>
            )}
          </>,
          document.body
        )}
      </div>
    </DragDropProvider>
  );
}
