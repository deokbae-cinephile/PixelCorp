import { useEffect, useRef, useState } from 'react';

// 이만큼(px) 당겼다 놓으면 새로 읽는다
export const PULL_THRESHOLD = 70;

/** 화면 맨 위에서 아래로 당겼다 놓으면(터치) onRefresh를 부른다 (Pull to Refresh, v4.0.0).
 *  카드 끌기 손잡이(data-no-pull)에서 시작한 터치는 무시한다 */
export function usePullToRefresh(onRefresh: () => Promise<void>) {
  const [pull, setPull] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  // 터치 이벤트는 한 번만 붙이고 최신 함수·상태는 ref로 읽는다
  const refreshRef = useRef(onRefresh);
  const busyRef = useRef(false);
  useEffect(() => {
    refreshRef.current = onRefresh;
  }, [onRefresh]);

  useEffect(() => {
    let startY: number | null = null;
    let distance = 0;
    const start = (e: TouchEvent) => {
      const fromHandle = e.target instanceof Element && e.target.closest('[data-no-pull]');
      // 맨 위에 있을 때만 당기기로 본다 (스크롤 중간의 아래 끌기는 보통 스크롤)
      startY = window.scrollY <= 0 && !busyRef.current && !fromHandle ? e.touches[0].clientY : null;
      distance = 0;
    };
    const move = (e: TouchEvent) => {
      if (startY === null) return;
      if (window.scrollY > 0) {
        startY = null;
        setPull(0);
        return;
      }
      distance = Math.max(0, e.touches[0].clientY - startY);
      setPull(Math.min(distance, PULL_THRESHOLD * 1.5));
    };
    const end = () => {
      if (startY === null) return;
      startY = null;
      setPull(0);
      if (distance < PULL_THRESHOLD) return;
      busyRef.current = true;
      setRefreshing(true);
      void refreshRef.current().finally(() => {
        busyRef.current = false;
        setRefreshing(false);
      });
    };
    window.addEventListener('touchstart', start, { passive: true });
    window.addEventListener('touchmove', move, { passive: true });
    window.addEventListener('touchend', end);
    window.addEventListener('touchcancel', end);
    return () => {
      window.removeEventListener('touchstart', start);
      window.removeEventListener('touchmove', move);
      window.removeEventListener('touchend', end);
      window.removeEventListener('touchcancel', end);
    };
  }, []);

  return { pull, refreshing };
}
