import { useCallback, useEffect, useRef, useState } from 'react';
import { api, type Alert, type AlertList } from '../services/api';
import { findingIssueDraft, LEVEL_PRIORITY } from '../services/inspection';
import { isInstalled, pushSupported, subscribePush } from '../services/push';
import { issueRef } from '../services/format';
import { fastScrollIntoView } from '../services/scroll';
import { useStoredOpen } from '../hooks/useStoredOpen';

// 알림을 다시 읽는 주기 (실시간 알림이 오면 그때도 바로 읽는다)
const POLL_MS = 30_000;

interface AlertPanelProps {
  /** 실시간 연결이 완전히 끊겼는지 (재연결 중은 제외) */
  wsDown: boolean;
  /** 알림이 가리키는 곳(앵커 id)으로 이동한다 */
  onNavigate: (anchor: string) => void;
}

const local = (id: string, text: string): Alert => ({ id, kind: '이상', text, anchor: null, finding: null });

/** 현황판 위의 알림: 이상·긴급·병목·점검. 점검 항목은 바로 이슈로 등록하고, 설치한 웹앱은 푸시를 켠다 */
export function AlertPanel({ wsDown, onNavigate }: AlertPanelProps) {
  const [list, setList] = useState<AlertList | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useStoredOpen('alerts');
  // 푸시를 누르고 들어온 알림 (주소의 ?alert= 또는 서비스 워커의 메시지)
  const [focusId, setFocusId] = useState(() => new URLSearchParams(window.location.search).get('alert'));
  const [registering, setRegistering] = useState<string | null>(null);
  const [registered, setRegistered] = useState<Record<string, number>>({});
  const [error, setError] = useState<string | null>(null);
  const [permission, setPermission] = useState(() => (pushSupported() ? Notification.permission : 'denied'));
  // 이 기기의 구독 등록이 실패했는지 (권한은 허용됐어도 다시 시도할 수 있게 따로 둔다)
  const [pushFailed, setPushFailed] = useState(false);
  // 조회 순번: 늦게 온 옛 응답이 새 결과를 덮지 않게 한다
  const requested = useRef(0);
  const applied = useRef(0);
  const boxRef = useRef<HTMLDetailsElement>(null);

  const load = useCallback(() => {
    const turn = ++requested.current;
    const apply = (next: AlertList | null) => {
      if (turn < applied.current) return;
      applied.current = turn;
      if (next) setList(next);
      setFailed(!next);
    };
    return api.getAlerts().then(apply, () => apply(null));
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), POLL_MS);
    const reload = () => void load();
    window.addEventListener('ws-message', reload);
    return () => {
      clearInterval(timer);
      window.removeEventListener('ws-message', reload);
    };
  }, [load]);

  useEffect(() => {
    if (!('serviceWorker' in navigator)) return;
    let latest = '';
    const onMessage = (event: MessageEvent<unknown>) => {
      const data = event.data as { type?: unknown; id?: unknown } | null;
      if (data?.type !== 'focus-alert' || typeof data.id !== 'string') return;
      const id = data.id;
      // 새 목록을 받은 뒤 초점을 준다: 방금 생긴 알림은 지금 목록에 없다
      // 잇달아 누르면 마지막에 누른 알림만 짚는다
      latest = id;
      void load().then(() => latest === id && setFocusId(id));
    };
    navigator.serviceWorker.addEventListener('message', onMessage);
    return () => navigator.serviceWorker.removeEventListener('message', onMessage);
  }, [load]);

  // 이미 허용한 기기는 열 때마다 구독을 다시 알린다 (서버가 잃었거나 브라우저가 바꿨을 수 있다)
  const pushKey = list?.pushKey;
  const connect = useCallback(
    (key: string) =>
      subscribePush(key).then(
        () => setPushFailed(false),
        () => setPushFailed(true)
      ),
    []
  );
  useEffect(() => {
    if (pushKey && permission === 'granted' && isInstalled()) void connect(pushKey);
  }, [pushKey, permission, connect]);

  const alerts: Alert[] = [
    ...(failed ? [local('server', '에이전트 서버에서 알림을 받지 못했습니다. 서버가 켜져 있는지 확인해 주세요.')] : []),
    ...(wsDown ? [local('ws', '실시간 연결이 끊겼습니다. 새로고침해 주세요.')] : []),
    ...(list?.alerts ?? [])
  ];

  // 푸시로 들어온 알림을 펼쳐 초점과 강조를 준다. 이미 해결돼 없으면 알림 목록 자체를 짚는다
  useEffect(() => {
    if (!focusId || !list || !boxRef.current) return;
    boxRef.current.open = true;
    const el = document.getElementById(`alert-${focusId}`) ?? boxRef.current;
    fastScrollIntoView(el);
    el.focus({ preventScroll: true });
    el.classList.add('nav-target');
    setTimeout(() => el.classList.remove('nav-target'), 2000);
    setFocusId(null);
    window.history.replaceState(window.history.state, '', window.location.pathname + window.location.hash);
  }, [focusId, list]);

  const register = async (alert: Alert) => {
    const finding = alert.finding;
    if (!finding) return;
    setRegistering(alert.id);
    setError(null);
    try {
      const draft = findingIssueDraft(finding.repo, finding.level, finding.text, finding.checked_at);
      const created = await api.createIssue(finding.repo, draft.title, draft.body, LEVEL_PRIORITY[finding.level]);
      setRegistered(prev => ({ ...prev, [alert.id]: created.number }));
      window.dispatchEvent(new Event('issues-changed'));
    } catch {
      setError('이슈를 등록하지 못했습니다. 다시 시도해 주세요.');
    } finally {
      setRegistering(null);
    }
  };

  const enablePush = async () => {
    // 이미 허용했으면 묻지 않고 등록만 다시 한다. 처음이면 허용한 뒤 위 효과가 등록한다
    if (permission === 'granted') {
      if (pushKey) await connect(pushKey);
      return;
    }
    setPermission(await Notification.requestPermission());
  };

  const offerPush = Boolean(pushKey) && pushSupported() && isInstalled() && (permission === 'default' || (permission === 'granted' && pushFailed));

  return (
    <section aria-label="알림" className="px-4 pt-4 sm:px-6 sm:pt-6 lg:px-8">
      <details
        ref={boxRef}
        tabIndex={-1}
        open={open}
        onToggle={e => setOpen(e.currentTarget.open)}
        className="border-2 border-crt-line px-3 py-1"
      >
        <summary className="min-h-[44px] flex items-center justify-between gap-2 cursor-pointer">
          <h2 className="font-semibold text-base">알림</h2>
          <span className="text-crt-dim text-sm">{alerts.length === 0 ? '-' : alerts.length}</span>
        </summary>
        {!list && !failed && alerts.length === 0 ? (
          <p role="status" className="pb-2 text-sm text-crt-dim">
            불러오는 중...
          </p>
        ) : alerts.length === 0 ? (
          <p className="pb-2 text-sm text-crt-dim">지금은 급한 일이나 막힌 곳이 없습니다.</p>
        ) : (
          <ul className="space-y-2 pb-2">
            {alerts.map(alert => (
              <li key={alert.id} id={`alert-${alert.id}`} tabIndex={-1} className="text-sm leading-snug border border-crt-line p-2">
                {alert.anchor ? (
                  <button type="button" onClick={() => alert.anchor && onNavigate(alert.anchor)} className="w-full text-left hover:bg-crt-line/20">
                    <span className="font-semibold mr-1">[{alert.kind}]</span>
                    {alert.text}
                    <span aria-hidden="true" className="text-crt-dim"> →</span>
                  </button>
                ) : (
                  <p>
                    <span className="font-semibold mr-1">[{alert.kind}]</span>
                    {alert.text}
                  </p>
                )}
                {alert.finding &&
                  (registered[alert.id] ? (
                    <p className="mt-2 text-xs text-crt-dim">등록됨 {issueRef(alert.finding.repo, registered[alert.id])}</p>
                  ) : (
                    <button
                      type="button"
                      onClick={() => void register(alert)}
                      disabled={registering === alert.id}
                      aria-label={`${alert.finding.text}: 이슈 등록`}
                      className="mt-2 min-h-[32px] px-3 border-2 border-crt-line text-xs hover:bg-crt-line/20 disabled:opacity-50"
                    >
                      {registering === alert.id ? '등록 중...' : '이슈 등록'}
                    </button>
                  ))}
              </li>
            ))}
          </ul>
        )}
      </details>
      {offerPush && (
        <button type="button" onClick={() => void enablePush()} className="mt-2 min-h-[44px] w-full border-2 border-crt-line text-sm hover:bg-crt-line/20">
          푸시 알림 받기
        </button>
      )}
      {pushFailed && (
        <p role="alert" className="mt-2 text-sm">
          푸시 알림을 켜지 못했습니다. 다시 시도해 주세요.
        </p>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm">
          {error}
        </p>
      )}
    </section>
  );
}
