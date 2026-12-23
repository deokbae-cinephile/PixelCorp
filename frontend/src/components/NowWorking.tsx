import { useEffect, useState } from 'react';
import { api, type ServerStatus } from '../services/api';
import { describeWork } from '../services/nowWorking';

// 실시간 알림을 놓쳐도 늦지 않게 이 간격으로 다시 읽는다
const POLL_MS = 10_000;

interface NowWorkingProps {
  // 문장을 누르면 그 이슈 카드로 스크롤하고 초점을 옮긴다
  onOpenIssue: (repo: string, id: number) => void;
}

/** 현황판 바로 아래 "지금은 개발자가 movie-app#11을 작업 중입니다." 한 줄 */
export function NowWorking({ onOpenIssue }: NowWorkingProps) {
  const [status, setStatus] = useState<ServerStatus | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const data = await api.getStatus();
        if (cancelled) return;
        setStatus(data);
        setFailed(false);
      } catch {
        if (!cancelled) setFailed(true);
      }
    };
    void load();
    const timer = setInterval(load, POLL_MS);
    // 단계 시작·끝, PR 감시 소식 같은 실시간 알림이 오면 바로 다시 읽는다
    window.addEventListener('ws-message', load);
    return () => {
      cancelled = true;
      clearInterval(timer);
      window.removeEventListener('ws-message', load);
    };
  }, []);

  // 마지막 조회가 실패했으면 지난 상태를 지금 일처럼 보이지 않는다
  const work = status && !failed ? describeWork(status) : null;
  const text = work?.text ?? (failed ? '서버 상태를 불러오지 못했습니다.' : '불러오는 중...');
  const target = work?.target;

  return (
    <section className="px-4 pb-6 sm:px-6 lg:px-8" aria-label="지금 하는 일">
      {/* 바뀌면 화면 읽기 프로그램에 조용히 알린다 */}
      <div role="status" className="border-2 border-crt-line text-sm text-crt-fg">
        {target ? (
          <button
            type="button"
            onClick={() => onOpenIssue(target.repo, target.id)}
            className="w-full px-4 py-3 text-left underline-offset-4 hover:underline"
          >
            {text}
          </button>
        ) : (
          <p className="px-4 py-3">{text}</p>
        )}
      </div>
    </section>
  );
}
