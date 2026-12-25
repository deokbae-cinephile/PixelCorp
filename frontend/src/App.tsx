import { useState, useEffect, useCallback, useRef } from 'react';
import { PullToRefresh } from './components/PullToRefresh';
import { AlertPanel } from './components/AlertPanel';
import { SettingsModal } from './components/SettingsModal';
import { StageBoard } from './components/StageBoard';
import { IssueModal } from './components/IssueModal';
import { ErrorBoundary } from './components/error/ErrorBoundary';
import { ConnectionStatus } from './components/ConnectionStatus';
import { AgentSummary } from './components/AgentSummary';
import { NowWorking } from './components/NowWorking';
import { KickoffPanel } from './components/KickoffPanel';
import { displayRepo, issueAnchor } from './services/format';
import { fastScrollIntoView, fastScrollTo } from './services/scroll';
import { api, issueCache, type ApiIssue } from './services/api';
import { useWebSocket } from './hooks/useWebSocket';
import { applyWsMessage, needsIssueReload } from './services/wsMessages';

// v4.0.0: 현황·점검 탭과 Swiper를 없애고 화면 하나(현황판·지금 하는 일·착수 질문·보드)로 둔다
function App() {
  // 현황판·지금 하는 일·착수 질문이 가리키는 곳으로 스크롤하고 초점과 잠깐 강조를 준다
  const navigate = (anchor: string) => {
    const el = document.getElementById(anchor);
    if (!el) return;
    // 접힌 칸·저장소 묶음 안의 카드는 펼친 뒤 이동한다
    for (let box = el.closest('details'); box; box = box.parentElement?.closest('details') ?? null) box.open = true;
    // 칸 자체로 이동하면 그 칸을 펼친다
    el.querySelector<HTMLDetailsElement>(':scope > details')?.setAttribute('open', '');
    fastScrollIntoView(el);
    el.focus({ preventScroll: true });
    el.classList.add('nav-target');
    setTimeout(() => el.classList.remove('nav-target'), 2000);
  };

  const [isModalOpen, setIsModalOpen] = useState(false);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  // 지난번에 받은 목록이 있으면 먼저 보여 주고, 새 목록이 오면 바꾼다
  const [issues, setIssues] = useState<ApiIssue[]>(() => issueCache.read() ?? []);
  // 보여 줄 목록이 있는지: 없으면 첫 조회가 끝날 때까지 로딩을, 실패하면 빈 보드 대신 안내만 보인다
  const [hasList, setHasList] = useState(() => issueCache.read() !== null);
  // 마지막 조회에서 목록 전체를 읽지 못했는지와, 일부만 못 읽은 저장소
  const [loadFailed, setLoadFailed] = useState(false);
  const [failedRepos, setFailedRepos] = useState<string[]>([]);
  const [retrying, setRetrying] = useState(false);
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

  // 못 읽은 저장소의 카드를 남길 때 쓰는 지금 목록 (실시간 알림으로 바뀐 단계까지 담긴 것)
  const issuesRef = useRef(issues);
  useEffect(() => {
    issuesRef.current = issues;
  }, [issues]);

  // 조회 순번: 늦게 온 옛 응답이 새 목록을 덮지 않게 마지막 요청의 응답만 반영한다
  const requestSeq = useRef(0);
  const loadIssues = useCallback(async () => {
    const seq = ++requestSeq.current;
    try {
      const { issues: fresh, failedRepos: failed } = await api.getIssues();
      if (seq !== requestSeq.current) return;
      const known = new Set(fresh.map(i => `${i.repo}#${i.id}`));
      const kept = issuesRef.current.filter(i => failed.includes(i.repo) && !known.has(`${i.repo}#${i.id}`));
      const next = [...fresh, ...kept];
      setIssues(next);
      issueCache.write(next);
      setFailedRepos(failed);
      setLoadFailed(false);
      setHasList(true);
    } catch (error) {
      if (seq !== requestSeq.current) return;
      console.error('이슈 로딩 실패:', error);
      setLoadFailed(true);
    }
  }, []);

  // 마운트 시 초기 로드, 이후에는 WebSocket 메시지 또는 이슈 변경 이벤트 수신 시 재로딩
  useEffect(() => {
    void loadIssues();

    // 짧은 시간에 메시지가 몰려도 재조회는 한 번만 한다 (GitHub API 호출 절약)
    let timer: ReturnType<typeof setTimeout> | null = null;
    const scheduleReload = () => {
      // 곧 다시 읽으므로 지금 오는 중인 옛 응답은 버린다 (방금 바뀐 단계를 잠깐 되돌리지 않게)
      requestSeq.current += 1;
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => void loadIssues(), 300);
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
      // 떠난 뒤 오는 응답은 버린다
      requestSeq.current += 1;
      if (timer) clearTimeout(timer);
      window.removeEventListener('ws-message', onWsMessage);
      window.removeEventListener('issues-changed', scheduleReload);
    };
  }, [loadIssues]);

  // 전부 다시 읽기: 이슈 목록을 바로 읽고, 현황·착수 질문도 새로 읽게 알린다 (모르는 알림 종류라 목록은 그대로 둔다)
  const reloadAll = useCallback(async () => {
    window.dispatchEvent(new CustomEvent('ws-message', { detail: { type: 'refresh' } }));
    await loadIssues();
  }, [loadIssues]);

  // 실시간 연결이 끊긴 동안의 알림은 다시 오지 않으므로, 다시 연결되면 전부 다시 읽는다
  const missedMessages = useRef(false);
  useEffect(() => {
    if (ws.isReconnecting) missedMessages.current = true;
    if (!ws.isConnected || !missedMessages.current) return;
    missedMessages.current = false;
    void reloadAll();
  }, [ws.isConnected, ws.isReconnecting, reloadAll]);

  // 다른 탭·앱에 있다가 돌아왔을 때도 다시 읽는다 (휴대폰은 뒤로 보낸 탭의 연결을 조용히 멈춘다)
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === 'visible') void reloadAll();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [reloadAll]);

  const retry = async () => {
    setRetrying(true);
    await reloadAll();
    setRetrying(false);
  };

  // 목록을 다 읽지 못했을 때의 안내와 다시 시도 버튼
  const failure = loadFailed
    ? `이슈 목록을 불러오지 못했습니다. 서버가 켜져 있는지 확인해 주세요.${hasList ? ' 지난번에 받은 목록을 보여 줍니다.' : ''}`
    : failedRepos.length > 0
      ? `${failedRepos.map(displayRepo).join(', ')}의 이슈를 다 읽지 못해 지난번에 받은 카드를 함께 보여 줍니다.`
      : null;
  const loadNotice = failure && (
    <div className="px-4 pt-4 sm:px-6 sm:pt-6 lg:px-8">
      <div className="px-3 py-2 border-2 border-crt-line text-crt-fg text-sm">
        <p role="alert">{failure}</p>
        <button
          type="button"
          onClick={() => void retry()}
          disabled={retrying}
          aria-busy={retrying}
          className="mt-2 min-h-[44px] border-2 border-crt-line bg-crt-fg/20 px-4 py-1 hover:bg-crt-fg/30 disabled:opacity-60 disabled:cursor-wait"
        >
          다시 시도
        </button>
      </div>
    </div>
  );

  return (
    <ErrorBoundary>
      <div className="flex flex-col min-h-screen bg-crt-bg text-crt-fg font-pixel">
        {/* 헤더: 로고·연결 상태. 스크롤해도 맨 위에 고정 */}
        <header className="sticky top-0 z-30 bg-crt-bg border-b-2 border-crt-line">
          <div className="flex items-center justify-between gap-4 px-4 py-3 sm:px-6 lg:px-8">
            {/* 로고를 누르면 설정 창 (개발자의 모델·preset) */}
            <h1 className="font-teko text-3xl font-bold tracking-wide glow">
              <button type="button" onClick={() => setIsSettingsOpen(true)} aria-haspopup="dialog" className="flex items-center gap-2 min-h-[40px]">
                {/* 뒤의 숨은 글과 붙어 읽히지 않게 한 칸 띈다 */}
                {__APP_NAME__}{' '}
                <svg aria-hidden="true" viewBox="0 0 24 24" className="w-5 h-5 text-crt-dim" fill="none" stroke="currentColor" strokeWidth="1.5">
                  <circle cx="12" cy="12" r="3" />
                  <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" />
                </svg>
                <span className="sr-only">설정</span>
              </button>
            </h1>
            <ConnectionStatus {...ws} />
          </div>
        </header>

        <PullToRefresh onRefresh={reloadAll}>
        {/* 하단 고정 버튼(56px)이 마지막 내용을 가리지 않게 그 높이만큼 아래 여백을 둔다 */}
        {!hasList && !loadFailed ? (
          // 처음 불러오는 동안은 헤더 아래 전체를 불러오는 중 화면으로 (현황판의 '-'가 0건처럼 보이지 않게)
          <main className="flex-1 flex flex-col items-center justify-center gap-3 pb-36 min-h-[60dvh]">
            <div role="status" className="flex flex-col items-center gap-3 text-crt-dim">
              <span className="inline-block w-8 h-8 border-2 border-crt-fg border-t-transparent rounded-full animate-spin motion-reduce:animate-none" aria-hidden="true" />
              <p className="glow animate-pulse motion-reduce:animate-none">대시보드를 불러오는 중...</p>
            </div>
          </main>
        ) : !hasList ? (
          // 한 번도 읽지 못했으면 "이슈가 없습니다"로 보이는 빈 보드 대신 실패만 알린다
          <main className="flex-1 pb-36">{loadNotice}</main>
        ) : (
        <main className="flex-1 pb-36">
          {loadNotice}
          {/* 현황판 위: 이상·긴급·병목·점검 알림 */}
          <AlertPanel wsDown={ws.gaveUp} onNavigate={navigate} />
          {/* 현황판: 대기 · 착수 · 개발 · QA · 종료 이슈 수, 누르면 그 칸으로 이동 */}
          <AgentSummary issues={issues} onSelect={navigate} />
          {/* 현황판 바로 아래: 누가 무슨 작업을 하고 있는지 실시간으로 */}
          <NowWorking onOpenIssue={(repo, id) => navigate(issueAnchor(repo, id))} />

          {/* 착수 질문: 개발자가 대표의 답을 기다리는 질문 (있을 때만 표시) */}
          <KickoffPanel onOpenIssue={(repo, id) => navigate(issueAnchor(repo, id))} />

          {/* 칸반 보드 */}
          <div className="px-4 py-6 sm:px-6 lg:px-8">
            <ErrorBoundary>
              <StageBoard issues={issues} setIssues={setIssues} />
            </ErrorBoundary>
          </div>
        </main>
        )}
        </PullToRefresh>

        {/* 맨 위로 버튼: 이슈 등록 버튼 바로 위, 같은 크기(40px) */}
        {showScrollTop && (
          <button
            type="button"
            onClick={scrollToTop}
            className="fixed right-4 sm:right-6 lg:right-8 w-10 h-10 bg-crt-fg/20 border-2 border-crt-line text-crt-fg shadow-lg hover:bg-crt-fg/30 transition-colors z-40 flex items-center justify-center text-xl font-bold"
            style={{ bottom: 'calc(1rem + 2.5rem + 0.5rem + env(safe-area-inset-bottom, 0px))' }}
            aria-label="맨 위로"
          >
            ↑
          </button>
        )}

        {/* 이슈 등록 버튼 (우측 하단): 형광 투명색 바탕, safe area 대응 */}
        <button
          type="button"
          onClick={() => setIsModalOpen(true)}
          className="fixed right-4 sm:right-6 lg:right-8 w-10 h-10 bg-crt-fg/20 border-2 border-crt-line text-crt-fg shadow-lg hover:bg-crt-fg/30 transition-colors z-40 flex items-center justify-center text-xl font-bold"
          style={{ bottom: 'calc(1rem + env(safe-area-inset-bottom, 0px))' }}
          aria-label="이슈 등록"
        >
          +
        </button>

        <IssueModal isOpen={isModalOpen} onClose={() => setIsModalOpen(false)} />
        <SettingsModal isOpen={isSettingsOpen} onClose={() => setIsSettingsOpen(false)} />
      </div>
    </ErrorBoundary>
  );
}

export default App;
