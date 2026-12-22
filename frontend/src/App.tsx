import { useState, useEffect, useCallback, useRef } from 'react';
import { StageBoard } from './components/StageBoard';
import { IssueModal } from './components/IssueModal';
import { SettingsModal } from './components/SettingsModal';
import { ErrorBoundary } from './components/error/ErrorBoundary';
import { ConnectionStatus } from './components/ConnectionStatus';
import { AgentSummary } from './components/AgentSummary';
import { NowWorking } from './components/NowWorking';
import { KickoffPanel } from './components/KickoffPanel';
import { Secretary } from './components/Secretary';
import type { AlertTarget } from './services/secretary';
import { issueAnchor } from './services/format';
import { fastScrollIntoView, fastScrollTo } from './services/scroll';
import { api, issueCache, type ApiIssue } from './services/api';
import { useWebSocket } from './hooks/useWebSocket';
import { usePullToRefresh } from './hooks/usePullToRefresh';
import { applyWsMessage, needsIssueReload } from './services/wsMessages';

// v4.0.0: 현황·점검 탭과 Swiper를 없애고 화면 하나(현황판·지금 하는 일·착수 질문·보드)로 둔다
function App() {
  // 비서 알림·현황판이 가리키는 곳으로 스크롤하고 초점과 잠깐 강조를 준다
  const navigate = (target: AlertTarget) => {
    const el = document.getElementById(target.anchor);
    if (!el) return;
    fastScrollIntoView(el);
    el.focus({ preventScroll: true });
    el.classList.add('nav-target');
    setTimeout(() => el.classList.remove('nav-target'), 2000);
  };

  const [isModalOpen, setIsModalOpen] = useState(false);
  // 지난번에 받은 목록이 있으면 먼저 보여 주고, 새 목록이 오면 바꾼다
  const [issues, setIssues] = useState<ApiIssue[]>(() => issueCache.read() ?? []);
  // 보여 줄 목록이 하나도 없을 때만 첫 조회가 끝날 때까지 로딩을 보여 준다
  const [isLoading, setIsLoading] = useState(() => issueCache.read() === null);
  // 스크롤을 내린 상태에서만 "맨 위로" 버튼을 보여 준다
  const [showScrollTop, setShowScrollTop] = useState(false);

  // WebSocket 연결은 앱 전체에서 여기 한 곳에서만 만든다 (탭당 1개)
  const ws = useWebSocket();

  useEffect(() => {
    const onScroll = () => setShowScrollTop(window.scrollY > 200);
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  // 맨 위로 이동 (동작 줄이기 설정이면 부드러운 스크롤 없이 바로 이동)
  const scrollToTop = () => {
    fastScrollTo(0);
  };

  // 이슈 데이터를 가져온다 (실패하면 null)
  const fetchIssues = useCallback(async () => {
    try {
      return await api.getIssues();
    } catch (error) {
      console.error('이슈 로딩 실패:', error);
      return null;
    }
  }, []);

  // 마운트 시 초기 로드, 이후에는 WebSocket 메시지 또는 이슈 변경 이벤트 수신 시 재로딩
  useEffect(() => {
    let cancelled = false;
    const refresh = async () => {
      const data = await fetchIssues();
      if (cancelled) return;
      if (data) {
        setIssues(data);
        issueCache.write(data);
      }
      setIsLoading(false);
    };
    void refresh();

    // 짧은 시간에 메시지가 몰려도 재조회는 한 번만 한다 (GitHub API 호출 절약)
    let timer: ReturnType<typeof setTimeout> | null = null;
    const scheduleReload = () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(refresh, 300);
    };

    // 알림에 담긴 변경은 먼저 화면에 바로 적용하고, 필요할 때만 뒤에서 전체 목록을 다시 읽어 맞춘다
    const onWsMessage = (event: Event) => {
      if (!(event instanceof CustomEvent)) return;
      setIssues(prev => applyWsMessage(prev, event.detail));
      // QA 진행 같은 알림마다 GitHub를 4번씩 부르지 않도록, 목록이 바뀔 수 있는 알림에서만 다시 읽는다
      if (needsIssueReload(event.detail)) scheduleReload();
    };

    window.addEventListener('ws-message', onWsMessage);
    window.addEventListener('issues-changed', scheduleReload);

    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
      window.removeEventListener('ws-message', onWsMessage);
      window.removeEventListener('issues-changed', scheduleReload);
    };
  }, [fetchIssues]);

  // 당겨서 새로고침: 이슈 목록을 바로 다시 읽고, 현황·착수 질문·비서도 새로 읽게 알린다 (모르는 알림 종류라 목록은 그대로 둔다)
  const reloadAll = useCallback(async () => {
    window.dispatchEvent(new CustomEvent('ws-message', { detail: { type: 'refresh' } }));
    const data = await fetchIssues();
    if (data) {
      setIssues(data);
      issueCache.write(data);
    }
  }, [fetchIssues]);
  const pullContentRef = useRef<HTMLDivElement>(null);
  const pullIndicatorRef = useRef<HTMLDivElement>(null);
  const { armed, refreshing } = usePullToRefresh(reloadAll, pullContentRef, pullIndicatorRef);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);

  return (
    <ErrorBoundary>
      <div className="flex flex-col min-h-screen bg-crt-bg text-crt-fg font-pixel">
        {/* 헤더: 로고·연결 상태. 스크롤해도 맨 위에 고정 */}
        <header className="sticky top-0 z-30 bg-crt-bg border-b-2 border-crt-line">
          <div className="flex items-center justify-between gap-4 px-4 py-3 sm:px-6 lg:px-8">
            <span className="font-teko text-3xl font-bold tracking-wide glow">{__APP_NAME__}</span>
            <ConnectionStatus {...ws} />
          </div>
        </header>

        <p role="status" className="sr-only">
          {refreshing ? '목록을 새로 읽는 중입니다' : ''}
        </p>

        {/* 당겨서 새로고침: 내용 전체가 손가락을 따라 내려오고(transform), 그 위 헤더 밑에 숨어 있던 안내가 드러난다 */}
        <div ref={pullContentRef} data-testid="pull-content" className="relative flex-1 flex flex-col will-change-transform">
          <div
            ref={pullIndicatorRef}
            aria-hidden="true"
            className="absolute inset-x-0 -top-14 h-14 flex items-center justify-center gap-2 text-sm text-crt-fg opacity-0"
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
        {/* 하단 고정 비서·설정(56px 두 개)과 버튼이 마지막 내용을 가리지 않게 그 높이만큼 아래 여백을 둔다 */}
        {isLoading ? (
          // 처음 불러오는 동안은 헤더 아래 전체를 불러오는 중 화면으로 (현황판의 '-'가 0건처럼 보이지 않게)
          <main className="flex-1 flex flex-col items-center justify-center gap-3 pb-36 min-h-[60dvh]">
            <div role="status" className="flex flex-col items-center gap-3 text-crt-dim">
              <span className="inline-block w-8 h-8 border-2 border-crt-fg border-t-transparent rounded-full animate-spin motion-reduce:animate-none" aria-hidden="true" />
              <p className="glow animate-pulse motion-reduce:animate-none">대시보드를 불러오는 중...</p>
            </div>
          </main>
        ) : (
        <main className="flex-1 pb-36">
          {/* 현황판: 대기 · 기획 · 디자인 · 개발 · 종료 이슈 수, 누르면 그 칸으로 이동 */}
          <AgentSummary issues={issues} onSelect={anchor => navigate({ anchor })} />
          {/* 현황판 바로 아래: 누가 무슨 작업을 하고 있는지 실시간으로 */}
          <NowWorking onOpenIssue={(repo, id) => navigate({ anchor: issueAnchor(repo, id) })} />

          {/* 착수 질문: 기획자가 대표의 답을 기다리는 질문 (있을 때만 표시) */}
          <KickoffPanel onOpenIssue={(repo, id) => navigate({ anchor: issueAnchor(repo, id) })} />

          {/* 칸반 보드 */}
          <div className="px-4 py-6 sm:px-6 lg:px-8">
            <ErrorBoundary>
              <StageBoard issues={issues} setIssues={setIssues} />
            </ErrorBoundary>
          </div>
        </main>
        )}
        </div>

        {/* 맨 위로 버튼: 이슈 등록 버튼 바로 위, 같은 크기 */}
        {showScrollTop && (
          <button
            type="button"
            onClick={scrollToTop}
            className="fixed right-4 sm:right-6 lg:right-8 w-14 h-14 bg-crt-fg/20 border-2 border-crt-line text-crt-fg shadow-lg hover:bg-crt-fg/30 transition-colors z-40 flex items-center justify-center text-2xl font-bold"
            style={{ bottom: 'calc(1rem + 3.5rem + 0.5rem + env(safe-area-inset-bottom, 0px))' }}
            aria-label="맨 위로"
          >
            ↑
          </button>
        )}

        {/* 플로팅 버튼 (우측 하단): 형광 투명색 바탕, safe area 대응 */}
        <button
          type="button"
          onClick={() => setIsModalOpen(true)}
          className="fixed right-4 sm:right-6 lg:right-8 w-14 h-14 bg-crt-fg/20 border-2 border-crt-line text-crt-fg shadow-lg hover:bg-crt-fg/30 transition-colors z-40 flex items-center justify-center text-2xl font-bold"
          style={{ bottom: 'calc(1rem + env(safe-area-inset-bottom, 0px))' }}
          aria-label="이슈 등록"
        >
          +
        </button>

        {/* 비서 (좌측 하단 고정)와 그 아래 설정 버튼 */}
        <Secretary
          issues={issues}
          wsDown={!ws.isConnected && !ws.isReconnecting}
          onNavigate={navigate}
          onOpenSettings={() => setIsSettingsOpen(true)}
        />

        <IssueModal isOpen={isModalOpen} onClose={() => setIsModalOpen(false)} />
        <SettingsModal isOpen={isSettingsOpen} onClose={() => setIsSettingsOpen(false)} />
      </div>
    </ErrorBoundary>
  );
}

export default App;
