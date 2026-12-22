import { afterEach, describe, expect, it, vi } from 'vitest';
import { fastScrollTo } from '../services/scroll';

// 동작 줄이기 설정만 바꾼 가짜 MediaQueryList (계약의 모든 항목을 채워 타입 검사를 받는다)
const setReduce = (reduce: boolean) => {
  const mql: MediaQueryList = {
    matches: reduce,
    media: '(prefers-reduced-motion: reduce)',
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false
  };
  return vi.spyOn(window, 'matchMedia').mockReturnValue(mql);
};

describe('fastScrollTo', () => {
  afterEach(() => vi.restoreAllMocks());

  it('동작 줄이기 설정이면 애니메이션 없이 바로 이동한다', () => {
    setReduce(true);
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
    fastScrollTo(500);
    expect(scrollTo).toHaveBeenCalledWith(0, 500);
  });

  it('보통은 짧은 애니메이션으로 이동하고 마지막에 목표 위치에 닿는다', () => {
    setReduce(false);
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation(cb => (frames.push(cb), frames.length));
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
    const now = performance.now();
    fastScrollTo(300);
    frames.shift()?.(now + 1000);
    expect(scrollTo).toHaveBeenLastCalledWith(0, 300);
  });

  it('긴 요소는 고정 헤더 바로 아래에 맞춰 머리가 가리지 않는다', async () => {
    setReduce(true);
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
    const header = document.createElement('header');
    vi.spyOn(header, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 100, 100));
    document.body.append(header);
    const tall = document.createElement('div');
    vi.spyOn(tall, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 900, 100, 5000));
    const { fastScrollIntoView } = await import('../services/scroll');
    fastScrollIntoView(tall);
    // 현재 위치(0) + 요소 위치(900) - 헤더(100) - 여백(8)
    expect(scrollTo).toHaveBeenCalledWith(0, 792);
    header.remove();
  });
});
