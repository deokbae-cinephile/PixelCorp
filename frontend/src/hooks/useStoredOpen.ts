import { useState } from 'react';

// 접고 편 상태를 다음에 열 때도 기억한다 (저장이 막힌 브라우저에서는 기본값)
export function useStoredOpen(key: string, fallback = true) {
  const name = `pixelcorp:open:${key}`;
  const [open, setOpen] = useState(() => {
    try {
      const saved = localStorage.getItem(name);
      return saved === null ? fallback : saved === '1';
    } catch {
      return fallback;
    }
  });
  const change = (next: boolean) => {
    setOpen(next);
    try {
      localStorage.setItem(name, next ? '1' : '0');
    } catch {
      // 저장하지 못해도 화면 동작에는 영향 없다
    }
  };
  return [open, change] as const;
}
