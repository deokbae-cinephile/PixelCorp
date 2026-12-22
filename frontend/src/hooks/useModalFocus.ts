import { useEffect, useRef, type RefObject } from 'react';
import { useBackToClose } from './useBackToClose';

/**
 * 모달 포커스 관리 공용 훅
 * - 열릴 때 모달 안 첫 조작 요소로 포커스 이동
 * - Tab은 모달 안에서만 순환, Escape로 닫기
 * - 닫히면 열기 전에 포커스가 있던 요소로 복귀
 * - 뒤로가기(모바일 뒤로가기 버튼 포함)로도 닫힌다
 * - 열린 동안 뒤 화면 스크롤 잠금
 */
export function useModalFocus(isOpen: boolean, dialogRef: RefObject<HTMLElement | null>, onClose: () => void) {
  useBackToClose(isOpen, onClose);

  // onClose가 렌더마다 새로 만들어져도 포커스 효과가 다시 실행되지 않도록 ref에 보관
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  // 팝업이 열린 동안 뒤 화면 스크롤을 잠근다. overflow만 바꿔 스크롤 위치는 그대로라 닫으면 보던 곳에 남는다
  useEffect(() => {
    if (!isOpen) return;
    const root = document.documentElement;
    const previous = root.style.overflow;
    root.style.overflow = 'hidden';
    return () => {
      root.style.overflow = previous;
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const trigger = document.activeElement as HTMLElement | null;
    const dialog = dialogRef.current;
    dialog?.querySelector<HTMLElement>('select, input, textarea, button')?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onCloseRef.current();
        return;
      }
      if (e.key !== 'Tab' || !dialog) return;
      const focusable = Array.from(
        dialog.querySelectorAll<HTMLElement>('button:not([disabled]), select, input, textarea')
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      // 처음·끝에서 벗어나려 하면 반대쪽으로 돌려 보낸다
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      trigger?.focus();
    };
  }, [isOpen, dialogRef]);
}
