import { useState, useEffect, useRef, useCallback } from 'react';

export interface WebSocketStatus {
  isConnected: boolean;
  reconnectAttempts: number;
  maxReconnectAttempts: number;
  nextRetryDelay: number | null; // 다음 재시도까지 남은 시간 (ms), 연결됨이면 null
  isReconnecting: boolean;      // 끊긴 뒤 다시 연결하는 중인지 (기다리는 동안과 시도하는 순간 모두)
  gaveUp: boolean;              // 정해진 횟수를 모두 실패해 더 시도하지 않는지
}

export interface UseWebSocketReturn extends WebSocketStatus {
  connect: () => void;
  disconnect: () => void;
}

const MAX_RECONNECT_ATTEMPTS = 10;
const BASE_RECONNECT_DELAY = 1000;
// 하트비트: 프록시·터널이 유휴 연결을 조용히 끊는 것을 감지하기 위해 주기적으로 ping을 보낸다
const PING_INTERVAL = 25000;
const PONG_TIMEOUT = 10000;

interface UseWebSocketOptions {
  /** 마운트 시 자동 연결 (기본값: true) */
  autoConnect?: boolean;
}

export function useWebSocket(url?: string, options: UseWebSocketOptions = {}): UseWebSocketReturn {
  const { autoConnect = true } = options;
  // 현재 접속한 호스트를 기준으로 WebSocket URL 결정 (https면 wss, http면 ws)
  const wsUrl = url ?? `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}/ws`;
  const [status, setStatus] = useState<WebSocketStatus>({
    isConnected: false,
    reconnectAttempts: 0,
    maxReconnectAttempts: MAX_RECONNECT_ATTEMPTS,
    nextRetryDelay: null,
    isReconnecting: false,
    gaveUp: false
  });

  const ws = useRef<WebSocket | null>(null);
  const reconnectAttempts = useRef(0);
  const reconnectTimeout = useRef<ReturnType<typeof setTimeout> | null>(null);
  const countdownInterval = useRef<ReturnType<typeof setInterval> | null>(null);
  const pingInterval = useRef<ReturnType<typeof setInterval> | null>(null);
  const pongTimeout = useRef<ReturnType<typeof setTimeout> | null>(null);
  // 사용자가 의도적으로 끊었는지(언마운트 포함) 구분해 자동 재연결을 막는다
  const intentionalClose = useRef(false);

  // 순환 참조(connect <-> scheduleReconnect) 방지를 위한 ref
  const connectRef = useRef<() => void>(() => {});

  // 재시도 카운트다운 타이머 (UI 표시용)
  const startCountdown = useCallback((delayMs: number) => {
    if (countdownInterval.current) {
      clearInterval(countdownInterval.current);
    }

    let remaining = delayMs;
    countdownInterval.current = setInterval(() => {
      remaining -= 100;
      setStatus(prev => ({ ...prev, nextRetryDelay: Math.max(0, remaining) }));
    }, 100);
  }, []);

  const stopCountdown = useCallback(() => {
    if (countdownInterval.current) {
      clearInterval(countdownInterval.current);
      countdownInterval.current = null;
    }
    setStatus(prev => ({ ...prev, nextRetryDelay: null }));
  }, []);

  const stopHeartbeat = useCallback(() => {
    if (pingInterval.current) clearInterval(pingInterval.current);
    if (pongTimeout.current) clearTimeout(pongTimeout.current);
    pingInterval.current = null;
    pongTimeout.current = null;
  }, []);

  const scheduleReconnect = useCallback(() => {
    // 의도적 종료이거나 이미 재연결이 예약돼 있으면 새로 예약하지 않는다
    if (intentionalClose.current || reconnectTimeout.current) return;
    if (reconnectAttempts.current >= MAX_RECONNECT_ATTEMPTS) {
      console.error('[ws] 최대 재연결 시도 횟수 초과');
      setStatus(prev => ({ ...prev, isReconnecting: false, nextRetryDelay: null, gaveUp: true }));
      return;
    }

    const delay = BASE_RECONNECT_DELAY * Math.pow(2, reconnectAttempts.current);
    reconnectAttempts.current += 1;

    console.log(`[ws] ${delay}ms 후 재연결 시도 (${reconnectAttempts.current}/${MAX_RECONNECT_ATTEMPTS})`);

    setStatus(prev => ({
      ...prev,
      reconnectAttempts: reconnectAttempts.current,
      isReconnecting: true,
      nextRetryDelay: delay
    }));

    startCountdown(delay);

    reconnectTimeout.current = setTimeout(() => {
      reconnectTimeout.current = null;
      stopCountdown();
      connectRef.current();
    }, delay);
  }, [startCountdown, stopCountdown]);

  const connect = useCallback(() => {
    if (ws.current && (ws.current.readyState === WebSocket.OPEN || ws.current.readyState === WebSocket.CONNECTING)) return;

    intentionalClose.current = false;
    setStatus(prev => (prev.gaveUp ? { ...prev, gaveUp: false } : prev));
    const socket = new WebSocket(wsUrl);
    ws.current = socket;

    socket.onopen = () => {
      setStatus({
        isConnected: true,
        reconnectAttempts: 0,
        maxReconnectAttempts: MAX_RECONNECT_ATTEMPTS,
        nextRetryDelay: null,
        isReconnecting: false,
        gaveUp: false
      });
      reconnectAttempts.current = 0;
      stopCountdown();

      // 주기적으로 ping을 보내고, 제한 시간 안에 응답이 없으면 연결이 죽은 것으로 보고 닫아 재연결한다
      stopHeartbeat();
      pingInterval.current = setInterval(() => {
        if (socket.readyState !== WebSocket.OPEN) return;
        socket.send(JSON.stringify({ type: 'ping' }));
        pongTimeout.current = setTimeout(() => socket.close(), PONG_TIMEOUT);
      }, PING_INTERVAL);
    };

    socket.onclose = () => {
      stopHeartbeat();
      // 교체된 이전 소켓의 늦은 close 이벤트는 무시
      if (ws.current !== socket) return;
      setStatus(prev => ({ ...prev, isConnected: false }));
      scheduleReconnect();
    };

    socket.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        // pong은 하트비트 확인용이므로 화면 갱신 이벤트로 전달하지 않는다
        if (data?.type === 'pong') {
          if (pongTimeout.current) clearTimeout(pongTimeout.current);
          pongTimeout.current = null;
          return;
        }
        window.dispatchEvent(new CustomEvent('ws-message', { detail: data }));
      } catch (error) {
        console.error('WebSocket message parse error:', error);
      }
    };

    // 오류 뒤에는 항상 close가 이어지므로 재연결은 onclose에서만 처리한다
    socket.onerror = () => {
      setStatus(prev => ({ ...prev, isConnected: false }));
    };
  }, [scheduleReconnect, stopCountdown, stopHeartbeat, wsUrl]);

  // connectRef를 통해 최신 connect 함수에 접근 (의존성 없이 참조)
  useEffect(() => {
    connectRef.current = connect;
  }, [connect]);

  const disconnect = useCallback(() => {
    intentionalClose.current = true;
    if (reconnectTimeout.current) {
      clearTimeout(reconnectTimeout.current);
      reconnectTimeout.current = null;
    }
    stopHeartbeat();
    stopCountdown();
    if (ws.current) {
      const socket = ws.current;
      ws.current = null;
      socket.close();
    }
  }, [stopCountdown, stopHeartbeat]);

  // 탭이 다시 보이거나 네트워크가 돌아오면 끊어진 연결을 즉시 복구
  useEffect(() => {
    const recover = () => {
      if (document.visibilityState === 'hidden' || intentionalClose.current || !autoConnect) return;
      if (!ws.current || ws.current.readyState === WebSocket.CLOSED) {
        if (reconnectTimeout.current) {
          clearTimeout(reconnectTimeout.current);
          reconnectTimeout.current = null;
        }
        reconnectAttempts.current = 0;
        connectRef.current();
      }
    };
    document.addEventListener('visibilitychange', recover);
    window.addEventListener('online', recover);
    return () => {
      document.removeEventListener('visibilitychange', recover);
      window.removeEventListener('online', recover);
    };
  }, [autoConnect]);

  // 마운트 시 자동 연결, 언마운트 시 해제
  useEffect(() => {
    if (autoConnect) {
      connectRef.current();
    }
    return () => {
      disconnect();
      if (countdownInterval.current) {
        clearInterval(countdownInterval.current);
      }
    };
  }, [autoConnect, disconnect]);

  return { ...status, connect, disconnect };
}
