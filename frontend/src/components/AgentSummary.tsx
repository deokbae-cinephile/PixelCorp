import { useMemo } from 'react';
import type { ApiIssue } from '../services/api';
import { stageAnchor } from '../services/format';
import { BOARD_STAGES, STAGE_NAMES, boardStage } from '../services/stages';

interface AgentSummaryProps {
  issues: ApiIssue[];
  // 칸을 누르면 보드의 해당 칸(앵커 id)으로 이동한다
  onSelect: (anchor: string) => void;
}

/** 단계별 이슈 수를 보여 주는 현황판: 대기 · 기획 · 디자인 · 개발 · 종료 다섯 칸 (모바일에서도 한 줄) */
export function AgentSummary({ issues, onSelect }: AgentSummaryProps) {
  const counts = useMemo(() => {
    const result: Record<string, number> = Object.fromEntries(BOARD_STAGES.map(s => [s, 0]));
    // PR 감시 중(qa)인 이슈는 개발 칸에 센다
    for (const issue of issues) {
      const stage = boardStage(issue.stage);
      if (stage in result) result[stage] += 1;
    }
    return result;
  }, [issues]);

  return (
    <section className="px-4 py-4 sm:px-6 sm:py-6 lg:px-8" aria-label="현황판">
      <div className="border-2 border-crt-line p-2 sm:p-4">
        {/* 휴대폰(390px)에서도 다섯 칸이 한 줄에 들어가게 간격·글자를 줄인다 */}
        <div className="grid grid-cols-5 gap-1 sm:gap-3">
          {BOARD_STAGES.map(stage => (
            <button
              type="button"
              key={stage}
              onClick={() => onSelect(stageAnchor(stage))}
              aria-label={`${STAGE_NAMES[stage]} ${counts[stage]}건, 보드의 ${STAGE_NAMES[stage]} 칸으로 이동`}
              className="min-h-[44px] min-w-0 border-2 border-crt-line px-1 py-2 sm:p-3 text-center hover:bg-crt-line/20"
            >
              <span className="block text-xs sm:text-sm text-crt-dim mb-0.5 sm:mb-1 whitespace-nowrap">{STAGE_NAMES[stage]}</span>
              <span className="block text-base sm:text-lg font-bold text-crt-fg">{counts[stage] === 0 ? '-' : counts[stage]}</span>
            </button>
          ))}
        </div>
      </div>
    </section>
  );
}

export default AgentSummary;
