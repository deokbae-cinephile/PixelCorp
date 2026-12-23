import { useRef, type ReactNode } from 'react';
import { usePullToRefresh } from '../hooks/usePullToRefresh';

interface PullToRefreshProps {
  onRefresh: () => Promise<void>;
  children: ReactNode;
}

/** 당겨서 새로고침: 내용 전체가 손가락을 따라 내려오고(transform), 그 위 헤더 밑에 숨어 있던 안내가 드러난다.
 *  당기는 상태를 이 컴포넌트 안에만 두어, 놓는 순간 대시보드 전체(children)가 다시 그려지지 않게 한다 */
export function PullToRefresh({ onRefresh, children }: PullToRefreshProps) {
  const contentRef = useRef<HTMLDivElement>(null);
  const indicatorRef = useRef<HTMLDivElement>(null);
  const { armed, refreshing } = usePullToRefresh(onRefresh, contentRef, indicatorRef);

  return (
    <>
      <p role="status" className="sr-only">
        {refreshing ? '목록을 새로 읽는 중입니다' : ''}
      </p>

      <div ref={contentRef} data-testid="pull-content" className="relative flex-1 flex flex-col will-change-transform">
        {/* 내려온 56px에 현황판의 위 여백(16px, 넓은 화면 24px)까지 높이로 잡아, 글자 위아래 간격이 같게 한다 */}
        <div
          ref={indicatorRef}
          aria-hidden="true"
          className="absolute inset-x-0 -top-14 h-18 sm:h-20 flex items-center justify-center gap-2 text-sm text-crt-fg opacity-0 pointer-events-none"
        >
          {refreshing ? (
            // 읽는 동안 도는 표시 (동작 줄이기면 멈춘다)
            <span className="inline-block w-4 h-4 border-2 border-crt-fg border-t-transparent rounded-full animate-spin motion-reduce:animate-none" />
          ) : (
            // 당긴 만큼 돌고, 문턱을 넘으면 위를 향한다
            <span className="inline-block glow" style={{ transform: armed ? 'rotate(180deg)' : 'rotate(min(var(--pull-turn, 0deg), 170deg))', transition: 'transform 160ms ease-out' }}>
              ↓
            </span>
          )}
          <span>{refreshing ? '새로 읽는 중...' : armed ? '놓으면 새로 읽어요' : '당겨서 새로고침'}</span>
        </div>
        {children}
      </div>
    </>
  );
}
