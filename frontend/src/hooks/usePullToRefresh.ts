import { useEffect, useRef, useState, type RefObject } from 'react';

// 화면이 이만큼(px) 내려온 뒤 놓으면 새로 읽는다 (손가락은 고무줄 저항 때문에 그 두 배쯤 당겨야 한다)
export const PULL_THRESHOLD = 50;
// 손가락이 움직인 거리 대비 화면이 따라오는 비율 (앱처럼 당길수록 버티는 느낌)
const RESISTANCE = 0.5;
// 화면이 내려올 수 있는 최대 거리와, 새로 읽는 동안 머무는 위치
const MAX_OFFSET = 110;
const HOLD_OFFSET = 56;
// 놓을 때 새로 읽는 위치로 가는 곡선과, 다 읽고 돌아갈 때 살짝 튕기는 곡선
const SETTLE = 'transform 220ms cubic-bezier(0.25, 0.8, 0.3, 1)';
const SPRING = 'transform 420ms cubic-bezier(0.34, 1.45, 0.64, 1)';

/** 화면 맨 위에서 아래로 당겼다 놓으면(터치) onRefresh를 부른다 (Pull to Refresh).
 *  손가락이 움직이는 동안에는 React 상태를 바꾸지 않고 contentRef·indicatorRef의 transform만 바꿔
 *  대시보드 전체가 매 프레임 다시 그려지지 않게 한다. 카드 끌기 손잡이(data-no-pull)에서 시작한 터치는 무시한다 */
export function usePullToRefresh(
  onRefresh: () => Promise<void>,
  contentRef: RefObject<HTMLElement | null>,
  indicatorRef: RefObject<HTMLElement | null>
) {
  // 문턱을 넘었는지와 읽는 중인지만 상태로 둔다 (한 번 당길 때 몇 번만 바뀐다)
  const [armed, setArmed] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const refreshRef = useRef(onRefresh);
  const busyRef = useRef(false);
  useEffect(() => {
    refreshRef.current = onRefresh;
  }, [onRefresh]);

  useEffect(() => {
    let startY: number | null = null;
    let offset = 0;
    let armedNow = false;
    // 터치를 시작할 때 한 번만 읽는다 (움직일 때마다 묻지 않게)
    let reducedMotion = false;

    // 화면을 offset만큼 내리고, 화살표는 당긴 만큼 돌린다
    const place = (y: number, transition: string) => {
      const content = contentRef.current;
      const indicator = indicatorRef.current;
      const motion = reducedMotion ? 'none' : transition;
      if (content) {
        content.style.transition = motion;
        content.style.transform = `translate3d(0, ${y}px, 0)`;
      }
      if (indicator) {
        indicator.style.transition = motion === 'none' ? 'none' : 'opacity 150ms linear';
        indicator.style.opacity = String(Math.min(1, y / PULL_THRESHOLD));
        indicator.style.setProperty('--pull-turn', `${Math.round((y / PULL_THRESHOLD) * 180)}deg`);
      }
    };
    const setArmedOnce = (next: boolean) => {
      if (armedNow === next) return;
      armedNow = next;
      setArmed(next);
    };

    const start = (e: TouchEvent) => {
      const fromHandle = e.target instanceof Element && e.target.closest('[data-no-pull]');
      // 맨 위에 있을 때만 당기기로 본다 (스크롤 중간의 아래 끌기는 보통 스크롤)
      startY = window.scrollY <= 0 && !busyRef.current && !fromHandle ? e.touches[0].clientY : null;
      offset = 0;
      reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
    };
    const move = (e: TouchEvent) => {
      if (startY === null) return;
      if (window.scrollY > 0) {
        startY = null;
        place(0, SETTLE);
        setArmedOnce(false);
        return;
      }
      const next = Math.min(Math.max(0, e.touches[0].clientY - startY) * RESISTANCE, MAX_OFFSET);
      // 위치가 그대로면(맨 위에서 위로 미는 스크롤, 최대까지 당긴 상태) 스타일을 다시 쓰지 않는다
      if (next === offset) return;
      offset = next;
      // 손가락을 따라가는 동안에는 곡선 없이 바로 옮긴다
      place(offset, 'none');
      setArmedOnce(offset >= PULL_THRESHOLD);
    };
    const end = () => {
      if (startY === null) return;
      startY = null;
      setArmedOnce(false);
      if (offset < PULL_THRESHOLD) {
        place(0, SPRING);
        return;
      }
      // 새로 읽는 위치로 이어서 미끄러지고, 다 읽으면 살짝 튕기며 제자리로
      busyRef.current = true;
      setRefreshing(true);
      place(HOLD_OFFSET, SETTLE);
      void refreshRef.current().finally(() => {
        busyRef.current = false;
        setRefreshing(false);
        place(0, SPRING);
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
  }, [contentRef, indicatorRef]);

  return { armed, refreshing };
}
