import { useEffect, useRef } from 'react';

type PopupHistoryState = { popup?: string } | null;

const currentPopup = () => (window.history.state as PopupHistoryState)?.popup;

// 팝업 기록을 오가는 동안에는 브라우저 스크롤 복원을 끈다.
// 켜 두면 닫을 때 부르는 history.back()이 스크롤을 열기 전 위치로 되돌려, 비서 알림으로 이동한 위치가 풀린다
let heldCount = 0;
let savedRestoration: ScrollRestoration = 'auto';
const holdScroll = () => {
  if (heldCount++ === 0) {
    savedRestoration = window.history.scrollRestoration;
    window.history.scrollRestoration = 'manual';
  }
};
const releaseScroll = () => {
  if (heldCount > 0 && --heldCount === 0) window.history.scrollRestoration = savedRestoration;
};

/**
 * 뒤로가기로 팝업 닫기 (모바일 뒤로가기 버튼·제스처, 브라우저 뒤로 버튼 공통)
 * - 열릴 때 같은 주소로 기록을 하나 넣어 두고, 뒤로가기로 그 기록을 벗어나면 닫는다
 * - X·Escape·바깥 누르기로 닫히면 넣어 둔 기록을 빼서 다음 뒤로가기가 한 번에 동작하게 한다
 */
export function useBackToClose(isOpen: boolean, onClose: () => void) {
  // onClose가 렌더마다 새로 만들어져도 기록을 다시 넣지 않도록 ref에 보관
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!isOpen) return;
    // 팝업마다 고유 표식: 겹쳐 열린 팝업은 위의 것부터 하나씩 닫힌다
    const marker = `popup-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    holdScroll();
    window.history.pushState({ ...(window.history.state as PopupHistoryState), popup: marker }, '');

    let closedByBack = false;
    const onPopState = () => {
      // 아직 이 팝업의 기록 위에 있으면(위에 겹친 팝업이 닫힌 경우) 그대로 둔다
      if (currentPopup() === marker) return;
      closedByBack = true;
      releaseScroll();
      onCloseRef.current();
    };
    window.addEventListener('popstate', onPopState);

    return () => {
      window.removeEventListener('popstate', onPopState);
      if (closedByBack) return;
      // 뒤로가기가 아닌 방법으로 닫혔다: 넣어 둔 기록을 뺀다.
      // 바로 다음에 새 팝업이 기록을 넣었으면(StrictMode 재실행 등) 그 기록을 지우지 않도록 한 박자 뒤에 확인한다
      setTimeout(() => {
        if (currentPopup() !== marker) {
          releaseScroll();
          return;
        }
        // 팝업이 열린 동안 바뀐 주소(예: 비서 알림으로 점검 탭 이동 → #inspect)는 기록을 뺀 뒤에도 유지한다
        const urlAtClose = window.location.href;
        window.addEventListener(
          'popstate',
          () => {
            if (window.location.href !== urlAtClose) window.history.replaceState(window.history.state, '', urlAtClose);
            releaseScroll();
          },
          { once: true }
        );
        window.history.back();
      }, 0);
    };
  }, [isOpen]);
}
