// 브라우저 기본 부드러운 스크롤은 느리고 속도를 정할 수 없어, 짧게 끝나는 스크롤을 직접 만든다
const DURATION_MS = 150;

const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** 세로 위치 top으로 빠르게 스크롤한다 (동작 줄이기 설정이면 바로 이동) */
export function fastScrollTo(top: number) {
  const target = Math.max(0, top);
  const start = window.scrollY;
  if (reduceMotion() || Math.abs(target - start) < 2) {
    window.scrollTo(0, target);
    return;
  }
  const begin = performance.now();
  const step = (now: number) => {
    const t = Math.min(1, (now - begin) / DURATION_MS);
    // 끝에서 천천히 멈추는 곡선 (ease-out)
    const eased = 1 - (1 - t) ** 3;
    window.scrollTo(0, start + (target - start) * eased);
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

// 스크롤해도 맨 위에 붙어 있는 헤더와 이동한 요소 사이의 여백(px)
const GAP_PX = 8;

/** 요소가 고정 헤더 아래 보이는 영역의 가운데 오도록 빠르게 스크롤한다.
 *  요소가 그 영역보다 길면(모바일의 긴 보드 칸 등) 머리가 헤더에 가리지 않게 헤더 바로 아래에 맞춘다 */
export function fastScrollIntoView(el: HTMLElement) {
  const rect = el.getBoundingClientRect();
  const headerHeight = document.querySelector('header')?.getBoundingClientRect().height ?? 0;
  const visible = window.innerHeight - headerHeight;
  const offset = rect.height >= visible - GAP_PX * 2 ? GAP_PX : (visible - rect.height) / 2;
  fastScrollTo(window.scrollY + rect.top - headerHeight - offset);
}
