import { useEffect, useId, useRef, useState } from 'react';
import { api, type ApiIssue, type RepoHealth, type ServerStatus } from '../services/api';
import { idleIssues, idleKey, secretaryAlerts, type AlertFinding, type AlertTarget } from '../services/secretary';
import { findingIssueDraft, findingKey, LEVEL_PRIORITY } from '../services/inspection';
import { issueRef } from '../services/format';
import secretaryImage from '../assets/secretary.png';
import { useBackToClose } from '../hooks/useBackToClose';

// 서버 현황을 다시 읽는 주기 (실시간 알림이 오면 그때도 바로 읽는다)
const STATUS_POLL_MS = 30_000;
// 이만큼 지난 다음 조회에서도 처리 중인 작업이 없어야 병목으로 본다 (알림이 몰려 바로 이어서 읽은 것은 두 번으로 세지 않는다)
const IDLE_CONFIRM_MS = 10_000;

interface SecretaryProps {
  issues: ApiIssue[];
  /** 실시간 연결이 완전히 끊겼는지 (재연결 중은 제외) */
  wsDown: boolean;
  /** 알림을 누르면 해당 위치로 이동한다 */
  onNavigate: (target: AlertTarget) => void;
  /** 비서 아래 톱니바퀴: 설정 창을 연다 */
  onOpenSettings: () => void;
}

/** 좌측 하단에 고정된 비서: 이상·긴급 이슈·병목을 모아 알린다 */
export function Secretary({ issues, wsDown, onNavigate, onOpenSettings }: SecretaryProps) {
  // 점검 알림에서 이슈를 등록하는 중인 항목과 등록한 결과(저장소|항목 → 이슈 번호)
  const [registering, setRegistering] = useState<string | null>(null);
  const [registered, setRegistered] = useState<Record<string, number>>({});
  const [registerError, setRegisterError] = useState<string | null>(null);
  const [status, setStatus] = useState<ServerStatus | null>(null);
  // 저장소 점검 결과 (서버가 5분 동안 함께 쓰므로 30초마다 읽어도 GitHub 호출은 늘지 않는다)
  const [health, setHealth] = useState<RepoHealth | null>(null);
  // 개발자의 착수 질문에 답을 기다리는 이슈 (긴급 알림으로 보인다)
  const [waiting, setWaiting] = useState<Array<{ repo: string; id: number }>>([]);
  // 처리 중인 작업이 없는 것으로 처음 보인 시각 (idleKey → ms). 다시 처리 중이 되거나 칸을 옮기면 지운다
  const [idleSince, setIdleSince] = useState<Record<string, number>>({});
  // 조회가 끝났을 때의 이슈 목록 (조회 함수는 처음 한 번만 만들어지므로 ref로 읽는다)
  const issuesRef = useRef(issues);
  useEffect(() => {
    issuesRef.current = issues;
  }, [issues]);
  const [statusFailed, setStatusFailed] = useState(false);
  const [open, setOpen] = useState(false);
  // 알림 목록도 팝업이라 뒤로가기(모바일 뒤로가기 버튼 포함)로 닫는다
  useBackToClose(open, () => setOpen(false));
  // 실행 시간 계산용 현재 시각 (현황을 읽을 때마다 갱신)
  const [now, setNow] = useState(() => Date.now());
  const panelId = useId();
  const buttonRef = useRef<HTMLButtonElement>(null);
  // 비서 버튼과 알림 목록을 감싼 영역 (이 밖을 누르면 목록을 닫는다)
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      // 현황과 질문은 함께 읽는다: 따로 읽으면 답을 기다리는 이슈가 잠깐 멈춘 것으로 보인다. 질문을 못 읽어도 나머지는 알린다
      const [data, questions] = await Promise.all([api.getStatus().catch(() => null), api.getKickoffQuestions().catch(() => null)]);
      if (cancelled) return;
      const at = Date.now();
      const asked = questions?.map(q => ({ repo: q.repo, id: q.issue_number }));
      if (asked) setWaiting(asked);
      setStatusFailed(data === null);
      setNow(at);
      if (data) {
        setStatus(data);
        const idle = idleIssues(issuesRef.current, data, asked ?? []).map(idleKey);
        setIdleSince(prev => Object.fromEntries(idle.map(key => [key, prev[key] ?? at])));
      }
      // 점검 실패는 비서의 다른 알림을 막지 않도록 조용히 넘긴다
      try {
        const h = await api.getRepoHealth();
        if (!cancelled) setHealth(h);
      } catch {
        // 점검 결과 없이 나머지 알림만 보인다
      }
    };
    void load();
    const timer = setInterval(load, STATUS_POLL_MS);
    // 단계 변경 알림이 오면 작업 현황도 바뀌었을 수 있으므로 바로 다시 읽는다
    window.addEventListener('ws-message', load);
    return () => {
      cancelled = true;
      clearInterval(timer);
      window.removeEventListener('ws-message', load);
    };
  }, []);

  // 열린 상태에서 Escape를 누르면 닫고 비서 버튼으로 초점을 돌린다
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      setOpen(false);
      buttonRef.current?.focus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  // 열린 상태에서 비서 영역 밖을 누르면 닫는다 (초점은 누른 곳에 그대로 둔다)
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: PointerEvent) => {
      if (rootRef.current && e.target instanceof Node && !rootRef.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  const confirmedIdle = new Set(Object.keys(idleSince).filter(key => now - idleSince[key] >= IDLE_CONFIRM_MS));
  const alerts = secretaryAlerts({ issues, status, statusFailed, wsDown, now, health, waiting, confirmedIdle });

  // 알림을 누르면 패널을 닫고 해당 위치로 이동한다
  const go = (target: AlertTarget) => {
    setOpen(false);
    onNavigate(target);
  };
  const summary = alerts.length === 0 ? '알릴 문제가 없습니다' : `알림 ${alerts.length}건`;

  // 점검 알림의 항목을 바로 이슈로 맡긴다 (점검 화면을 없애 이 자리로 옮김, v4.0.0)
  const register = async (finding: AlertFinding) => {
    const key = `${finding.repo}|${findingKey(finding.text)}`;
    setRegistering(key);
    setRegisterError(null);
    try {
      const draft = findingIssueDraft(finding.repo, finding.level, finding.text, finding.checkedAt);
      const created = await api.createIssue(finding.repo, draft.title, draft.body, LEVEL_PRIORITY[finding.level]);
      setRegistered(prev => ({ ...prev, [key]: created.number }));
      // 보드가 새 이슈를 바로 읽게 알린다
      window.dispatchEvent(new Event('issues-changed'));
    } catch {
      setRegisterError('이슈를 등록하지 못했습니다. 다시 시도해 주세요.');
    } finally {
      setRegistering(null);
    }
  };

  return (
    <div ref={rootRef} className="fixed left-4 sm:left-6 lg:left-8 z-40" style={{ bottom: 'calc(1rem + env(safe-area-inset-bottom, 0px))' }}>
      {open && (
        <section
          id={panelId}
          aria-label="비서 알림"
          className="absolute bottom-full left-0 mb-2 w-80 max-w-[calc(100vw-2rem)] max-h-[60vh] overflow-y-auto border-2 border-crt-line bg-screen text-crt-fg shadow-lg p-3"
        >
          {alerts.length === 0 ? (
            <p className="text-sm text-crt-dim">지금은 급한 일이나 막힌 곳이 없습니다.</p>
          ) : (
            <ul className="space-y-3">
              {alerts.map(alert => {
                const key = alert.finding ? `${alert.finding.repo}|${findingKey(alert.finding.text)}` : '';
                const done = alert.finding ? registered[key] : undefined;
                return (
                  // 알림마다 테두리로 칸을 나눈다 (여러 알림이 한 덩어리로 보이지 않게)
                  <li key={`${alert.kind}:${alert.text}`} className="text-sm leading-snug border border-crt-line p-2">
                    {alert.target ? (
                      // 이동할 곳이 있는 알림은 버튼으로 둔다 (누르면 해당 카드로 이동)
                      <button
                        type="button"
                        onClick={() => alert.target && go(alert.target)}
                        className="w-full text-left px-1 py-1 -mx-1 hover:bg-crt-line/20"
                      >
                        <span className="font-semibold mr-1 text-crt-fg">[{alert.kind}]</span>
                        {alert.text}
                        <span aria-hidden="true" className="text-crt-dim"> →</span>
                      </button>
                    ) : (
                      <p>
                        <span className="font-semibold mr-1 text-crt-fg">[{alert.kind}]</span>
                        {alert.text}
                      </p>
                    )}
                    {alert.finding && (
                      <div className="mt-2">
                        {done ? (
                          <p className="text-xs text-crt-dim">등록됨 {issueRef(alert.finding.repo, done)}</p>
                        ) : (
                          <button
                            type="button"
                            onClick={() => alert.finding && void register(alert.finding)}
                            disabled={registering === key}
                            aria-label={`${alert.finding.text}: 이슈 등록`}
                            className="min-h-[32px] px-3 border-2 border-crt-line text-xs hover:bg-crt-line/20 disabled:opacity-50"
                          >
                            {registering === key ? '등록 중...' : '이슈 등록'}
                          </button>
                        )}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {registerError && (
            <p role="alert" className="mt-2 text-xs text-crt-fg">
              {registerError}
            </p>
          )}
        </section>
      )}

      <button
        ref={buttonRef}
        type="button"
        onClick={() => setOpen(v => !v)}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-label={`비서: ${summary}`}
        // 박스 없이 이미지만 보인다. 누르는 영역은 56px로 두고, 키보드 초점은 전역 :focus-visible 외곽선으로 보인다
        className="relative w-14 h-14 flex items-center justify-center hover:brightness-110 transition-[filter]"
      >
        {/* 원본 비서를 형광 초록 명암으로 다시 칠한 그림. 글자처럼 초록빛이 번지게 한다 */}
        <img
          src={secretaryImage}
          alt=""
          aria-hidden="true"
          className="w-14 h-14"
          style={{ filter: 'drop-shadow(0 0 4px rgb(var(--glow-rgb) / 0.6))' }}
        />
        {/* 알림 개수 배지: 종류와 관계없이 프라이머리 색 하나로 (종류는 알림 앞의 [이상]·[긴급] 글자로 구분) */}
        {alerts.length > 0 && (
          <span
            aria-hidden="true"
            className="absolute -top-2 -right-2 min-w-[1.5rem] h-6 px-1 flex items-center justify-center text-xs font-bold bg-crt-fg text-crt-bg"
          >
            {alerts.length}
          </span>
        )}
      </button>

      {/* 비서 바로 아래 설정 버튼 (개발자의 모델·preset) */}
      <button
        type="button"
        onClick={onOpenSettings}
        aria-label="설정"
        // 비서처럼 테두리 없이 아이콘만 보이고, 누르는 영역은 비서와 같은 56px (키보드 초점은 전역 :focus-visible 외곽선)
        // 평소에는 보조 글자색으로 비서·칸 테두리와 밝기를 맞추고, 올리거나 초점이 오면 글자색으로 밝힌다
        className="mt-2 w-14 h-14 flex items-center justify-center text-crt-dim hover:text-crt-fg focus-visible:text-crt-fg transition-colors"
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 24 24"
          // 비서 그림이 56px 칸 안에서 실제로 보이는 폭(약 48px)과 같게 맞춘다 (누르는 영역은 56px 그대로)
          className="w-12 h-12"
          fill="none"
          stroke="currentColor"
          // 선을 얇게 하고 번짐을 줄여 혼자 튀지 않게 한다
          strokeWidth="1.2"
          style={{ filter: 'drop-shadow(0 0 3px rgb(var(--glow-rgb) / 0.3))' }}
        >
          <circle cx="12" cy="12" r="3" />
          <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" />
        </svg>
      </button>

      {/* 화면 읽기 프로그램에 알림 개수 변화를 알린다 */}
      <p role="status" className="sr-only">
        {summary}
      </p>
    </div>
  );
}
