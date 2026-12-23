import { useEffect, useRef, useState } from 'react';
import { useModalFocus } from '../hooks/useModalFocus';
import { api, PRIORITIES, type ApiIssue, type IssueActivity, type IssuePriority } from '../services/api';
import { displayRepo, formatDuration, formatKst, issueRef, stripBackticks, stripMarkers, summaryLine } from '../services/format';

// PR 상태 표기
const PR_STATE: Record<string, string> = { open: '진행 중', closed: '닫힘', merged: '병합됨' };
// 디자인 QA 캡처: 레퍼런스와 완성 화면을 같은 줄에 나란히 비교한다 (데스크톱 한 줄, 모바일 한 줄)
const DESIGN_SHOTS = [
  { key: 'reference-desktop', label: '레퍼런스 첫 화면 (PC)', view: 'desktop' },
  { key: 'app-desktop', label: '완성 화면 (PC)', view: 'desktop' },
  { key: 'reference-mobile', label: '레퍼런스 첫 화면 (모바일)', view: 'mobile' },
  { key: 'app-mobile', label: '완성 화면 (모바일)', view: 'mobile' }
] as const;
// 화면 대상별로 보여 줄 캡처: PC Only면 PC만, Mobile Only면 모바일만 (v4.0.0)
const TARGET_VIEWS: Record<string, string[]> = { pc: ['desktop'], mobile: ['mobile'], responsive: ['desktop', 'mobile'] };
// 소요 시간에 보여 줄 구간 이름 (보여 주는 순서대로). 답 대기는 기획자의 질문에 대표가 답할 때까지 기다린 시간이다
const DURATION_LABELS: Array<[string, string]> = [['pending', '대기'], ['kickoff', '기획'], ['waiting', '답 대기'], ['design', '디자인'], ['development', '개발']];

interface IssueDetailModalProps {
  issue: ApiIssue | null;
  stageName: string;
  onClose: () => void;
  onPriorityChange: (issue: ApiIssue, priority: IssuePriority) => void;
  /** 멈춘 이슈를 그 칸에서 다시 진행한다 (같은 칸에는 끌어 놓을 수 없어서 버튼으로 한다) */
  onResume?: (issue: ApiIssue) => void;
  /** 손으로 종료해 멈춘 계획 이슈의 다음 단계를 시작한다 (성공하면 true) */
  onStartNextStage?: (issue: ApiIssue) => Promise<boolean>;
}

/** 이슈 상세 창: 이슈 등록 창과 같은 디자인. 내용을 확인하고 중요도를 바꾼다 (단계는 카드를 끌어서 옮긴다) */
export function IssueDetailModal({ issue, stageName, onClose, onPriorityChange, onResume, onStartNextStage }: IssueDetailModalProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  useModalFocus(issue !== null, dialogRef, onClose);
  // 진행 기록: 창을 열 때 읽어 이슈 키와 함께 둔다 (다른 이슈 기록이 잠깐 보이지 않도록 키가 같을 때만 쓴다)
  const repo = issue?.repo;
  const number = issue?.id;
  const key = repo && number ? `${repo}#${number}` : null;
  const [loaded, setLoaded] = useState<{ key: string; data: IssueActivity | null } | null>(null);
  // 다음 단계 시작 요청 상태 (이슈 키와 함께 둔다: 다른 이슈 창에 이어지지 않게)
  const [nextStage, setNextStage] = useState<{ key: string; state: 'busy' | 'done' } | null>(null);

  useEffect(() => {
    if (!repo || !number) return;
    let cancelled = false;
    const k = `${repo}#${number}`;
    api.getIssueActivity(repo, number).then(
      data => !cancelled && setLoaded({ key: k, data }),
      () => !cancelled && setLoaded({ key: k, data: null })
    );
    return () => {
      cancelled = true;
    };
  }, [repo, number]);

  // undefined=읽는 중, null=실패
  const activity = loaded && loaded.key === key ? loaded.data : undefined;

  if (!issue) return null;
  // 서버가 넣은 숨은 표식은 빼고 사람이 읽을 내용만 보인다
  const body = stripMarkers(issue.body ?? '');
  const current = issue.priority ?? '보통';
  const stopped = issue.stopped && issue.stage !== 'closed';
  // 멈춘 사유: 서버가 남긴 가장 최근 경고 코멘트의 첫 줄
  const stopReason = stopped ? activity?.comments.map(c => summaryLine(c.body)).reverse().find(line => line.startsWith('⚠️')) : undefined;
  const timeline = activity?.timeline;
  const spent = timeline ? DURATION_LABELS.filter(([name]) => (timeline.stages[name] ?? 0) > 0) : [];
  const nextStageState = nextStage && nextStage.key === key ? nextStage.state : null;
  // 서버가 멈춘 단계라고 알려 준 계획 이슈에서, 아직 시작하지 않았을 때만 버튼을 보인다
  const canStartNextStage = Boolean(activity?.next_stage_ready && onStartNextStage && key) && nextStageState !== 'done';
  const startNextStage = async () => {
    if (!onStartNextStage || !key || nextStageState === 'busy') return;
    setNextStage({ key, state: 'busy' });
    const ok = await onStartNextStage(issue);
    // 실패하면 다시 누를 수 있게 되돌린다 (사유는 토스트로 보인다)
    setNextStage(ok ? { key, state: 'done' } : null);
  };

  return (
    <div
      ref={dialogRef}
      className="fixed inset-0 z-50 flex items-center justify-center"
      role="dialog"
      aria-modal="true"
      aria-labelledby="issue-detail-title"
    >
      {/* 배경 오버레이 */}
      <div className="absolute inset-0 bg-black/85" onClick={onClose} aria-hidden="true" />

      {/* 모달 내용 */}
      <div className="relative w-full max-w-lg mx-4 max-h-[calc(100dvh-2rem)] overflow-y-auto border-2 border-crt-line bg-screen shadow-lg">
        {/* 헤더 */}
        <div className="flex items-center justify-between px-4 py-2 border-b-2 border-crt-line">
          <h2 id="issue-detail-title" className="text-lg font-semibold text-crt-fg">
            이슈: {issueRef(issue.repo, issue.id)}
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

        <div className="p-4 space-y-4">
          <div>
            <span className="block text-sm text-crt-dim mb-1">제목</span>
            <p className="text-crt-fg">{issue.title}</p>
          </div>

          <div>
            <span className="block text-sm text-crt-dim mb-1">저장소</span>
            <p className="text-crt-fg break-all">{displayRepo(issue.repo)}</p>
          </div>

          <div>
            <span className="block text-sm text-crt-dim mb-1">단계</span>
            <p className="text-crt-fg">
              {stageName}
              {stopped && <span className="ml-2 text-xs px-2 py-1 border border-red-400 text-red-400">멈춤</span>}
            </p>
            {stopped && (
              <>
                <p className="mt-1 text-sm text-crt-fg">
                  {stopReason ?? '서버가 스스로 다음으로 넘기지 못했습니다.'} 아래 진행 기록을 확인한 뒤 다시 진행을 누르면 이 단계부터 이어 갑니다.
                </p>
                {onResume && (
                  <button
                    type="button"
                    onClick={() => onResume(issue)}
                    className="mt-2 min-h-[44px] border-2 border-crt-line bg-crt-fg/20 px-4 py-1 hover:bg-crt-fg/30"
                  >
                    다시 진행
                  </button>
                )}
              </>
            )}
            {/* 마지막 작업을 손으로 종료하면 다음 단계를 만들지 않는다: 대표가 이어 가려면 이 버튼으로 시작한다 */}
            {canStartNextStage && (
              <>
                <p className="mt-1 text-sm text-crt-fg">이 단계의 작업을 손으로 모두 닫아 다음 단계를 시작하지 않았습니다.</p>
                <button
                  type="button"
                  onClick={() => void startNextStage()}
                  disabled={nextStageState === 'busy'}
                  aria-busy={nextStageState === 'busy'}
                  className="mt-2 min-h-[44px] border-2 border-crt-line bg-crt-fg/20 px-4 py-1 hover:bg-crt-fg/30 disabled:opacity-60 disabled:cursor-wait"
                >
                  다음 단계 시작
                </button>
              </>
            )}
          </div>

          {/* 소요 시간: 종료한 이슈는 종료까지 걸린 시간, 진행 중이면 지금까지의 경과 (단계별로 나눠 보인다) */}
          {timeline && timeline.total_seconds > 0 && (
            <div>
              <span id="issue-detail-duration" className="block text-sm text-crt-dim mb-1">소요 시간</span>
              <div role="group" aria-labelledby="issue-detail-duration" className="text-sm text-crt-fg">
                <p>
                  {timeline.closed ? '종료까지 ' : '지금까지 '}
                  <strong>{formatDuration(timeline.total_seconds)}</strong>
                </p>
                {spent.length > 0 && (
                  <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-crt-dim">
                    {spent.map(([name, label]) => (
                      <div key={name} className="contents">
                        <dt>{label}</dt>
                        <dd className="text-crt-fg">{formatDuration(timeline.stages[name])}</dd>
                      </div>
                    ))}
                  </dl>
                )}
              </div>
            </div>
          )}

          {/* 상세 내용: 외부 입력이므로 글자 그대로(줄바꿈만 유지) 보여 주고, 길면 안에서 스크롤 */}
          <div>
            <span id="issue-detail-body-label" className="block text-sm text-crt-dim mb-1">상세 내용</span>
            <div
              role="region"
              aria-labelledby="issue-detail-body-label"
              tabIndex={0}
              className="px-3 py-2 border-2 border-crt-line text-crt-fg text-sm whitespace-pre-wrap break-words max-h-48 overflow-y-auto"
            >
              {body ? body : <span className="text-crt-dim">내용이 없습니다</span>}
            </div>
          </div>

          {/* 기획서: 기획자가 쓴 최신 기획서를 GitHub에 가지 않고 바로 본다 (외부 입력이라 글자 그대로, 길면 안에서 스크롤) */}
          {activity?.plan && (
            <div>
              <span id="issue-detail-plan" className="block text-sm text-crt-dim mb-1">기획서</span>
              <div
                role="region"
                aria-labelledby="issue-detail-plan"
                tabIndex={0}
                className="px-3 py-2 border-2 border-crt-line text-crt-fg text-sm whitespace-pre-wrap break-words max-h-64 overflow-y-auto"
              >
                {stripBackticks(activity.plan)}
              </div>
            </div>
          )}

          {/* 디자인 명세: 디자이너가 쓴 화면 명세 (화면 작업만, 글자 그대로, 길면 안에서 스크롤) */}
          {activity?.design_spec && (
            <div>
              <span id="issue-detail-spec" className="block text-sm text-crt-dim mb-1">디자인 명세</span>
              <div
                role="region"
                aria-labelledby="issue-detail-spec"
                tabIndex={0}
                className="px-3 py-2 border-2 border-crt-line text-crt-fg text-sm whitespace-pre-wrap break-words max-h-64 overflow-y-auto"
              >
                {stripBackticks(activity.design_spec)}
              </div>
            </div>
          )}

          {/* 디자인 QA: 레퍼런스 첫 화면과 완성 화면을 같은 크기로 찍어 나란히 보이고 점수·차이를 적는다 (화면 작업 PR만) */}
          {activity?.design_qa && (
            <div>
              <span id="issue-detail-design" className="block text-sm text-crt-dim mb-1">디자인 QA</span>
              <div role="region" aria-labelledby="issue-detail-design" className="space-y-2 text-sm">
                <p className="text-crt-fg">
                  {activity.design_qa.score ?? '-'}점 (기준 {activity.design_qa.pass_score}점,{' '}
                  {(activity.design_qa.score ?? 0) >= activity.design_qa.pass_score ? '통과' : '미달'})
                </p>
                {activity.design_qa.diffs.length > 0 && (
                  <ul className="list-disc pl-5 space-y-1 text-crt-fg break-words">
                    {activity.design_qa.diffs.map(d => (
                      <li key={d}>{stripBackticks(d)}</li>
                    ))}
                  </ul>
                )}
                <div className="grid grid-cols-2 gap-2">
                  {DESIGN_SHOTS.filter(
                    shot => activity.design_qa?.images[shot.key] && TARGET_VIEWS[activity.design_qa?.target ?? 'responsive'].includes(shot.view)
                  ).map(shot => (
                    <figure key={shot.key} className="min-w-0">
                      {/* 누르면 원래 크기로 새 창에서 본다 */}
                      <a href={activity.design_qa?.images[shot.key]} target="_blank" rel="noreferrer">
                        <img src={activity.design_qa?.images[shot.key]} alt={shot.label} className="w-full border border-crt-line" loading="lazy" />
                      </a>
                      <figcaption className="text-xs text-crt-dim mt-1">{shot.label}</figcaption>
                    </figure>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* 진행 기록: 에이전트 PR 링크와 최근 코멘트(GitHub에 가지 않아도 진행을 볼 수 있게) */}
          <div>
            <span id="issue-detail-activity" className="block text-sm text-crt-dim mb-1">진행 기록</span>
            <div role="region" aria-labelledby="issue-detail-activity" className="space-y-2 text-sm">
              {activity === undefined && <p role="status" className="text-crt-dim">불러오는 중...</p>}
              {activity === null && <p className="text-crt-dim">진행 기록을 불러오지 못했습니다.</p>}
              {activity && activity.pulls.length > 0 && (
                <ul className="space-y-1">
                  {activity.pulls.map(pr => (
                    <li key={pr.number}>
                      <a href={pr.url} target="_blank" rel="noreferrer" className="underline text-crt-fg">
                        PR #{pr.number}
                      </a>{' '}
                      <span className="text-crt-dim">({PR_STATE[pr.state] ?? pr.state})</span>
                    </li>
                  ))}
                </ul>
              )}
              {activity && activity.comments.length === 0 && <p className="text-crt-dim">코멘트가 없습니다.</p>}
              {activity?.comments.map(c => (
                // 첫 줄(제목)만 간략히 보이고, 자세한 내용은 GitHub 코멘트로 연다
                <div key={c.created_at + c.user} className="px-3 py-2 border border-crt-line break-words">
                  <span className="block text-xs text-crt-dim mb-1">{c.user} · {formatKst(c.created_at)}</span>
                  {summaryLine(c.body)}
                  {c.url && (
                    <>
                      {' '}
                      <a href={c.url} target="_blank" rel="noreferrer" className="underline text-crt-fg">
                        GitHub에서 보기<span className="sr-only"> (새 창)</span>
                      </a>
                    </>
                  )}
                </div>
              ))}
            </div>
          </div>

          <div>
            <span id="issue-detail-priority" className="block text-sm text-crt-dim mb-1">중요도</span>
            <div className="flex gap-2" role="group" aria-labelledby="issue-detail-priority">
              {PRIORITIES.map(p => (
                <button
                  key={p}
                  type="button"
                  aria-pressed={current === p}
                  onClick={() => {
                    onPriorityChange(issue, p);
                    onClose();
                  }}
                  className={`flex-1 px-3 py-2 border-2 transition-colors ${
                    current === p
                      ? 'border-crt-fg bg-crt-fg/20 text-crt-fg'
                      : 'border-crt-line text-crt-dim hover:border-crt-fg'
                  }`}
                >
                  {p}
                </button>
              ))}
            </div>
          </div>

          {/* 내용이 길어 스크롤하면 위쪽 X가 멀어져 닫기 어려웠다: 맨 아래에도 가로 전체 닫기 버튼을 둔다 (대표 요청) */}
          <button
            type="button"
            onClick={onClose}
            className="w-full min-h-[48px] border-2 border-crt-line text-crt-fg hover:border-crt-fg hover:bg-crt-fg/10"
          >
            닫기
          </button>
        </div>
      </div>
    </div>
  );
}
