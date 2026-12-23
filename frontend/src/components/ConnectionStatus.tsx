import type { WebSocketStatus } from '../hooks/useWebSocket';

type ConnectionStatusProps = WebSocketStatus;

/**
 * WebSocket 연결 상태 표시 컴포넌트
 * - 연결됨: 초록 점 + "실시간"
 * - 연결 중(처음), 재연결 중(시도 횟수/남은 시간): 노란색 점
 * - 끊김: 빨간색 점 + "연결 끊김"
 */
// 연결은 App에서 한 번만 만들고, 이 컴포넌트는 받은 상태만 표시한다 (탭당 연결 1개 유지)
export function ConnectionStatus({ isConnected, reconnectAttempts, maxReconnectAttempts, nextRetryDelay, isReconnecting, gaveUp }: ConnectionStatusProps) {

  const getStatusInfo = () => {
    if (isConnected) {
      return {
        color: 'bg-green-500',
        text: '실시간',
        detail: ''
      };
    }

    if (isReconnecting) {
      return {
        color: 'bg-yellow-500',
        text: '재연결 중',
        detail: `(${reconnectAttempts}/${maxReconnectAttempts})${nextRetryDelay ? ` ${Math.ceil(nextRetryDelay / 1000)}초 후` : ''}`
      };
    }

    if (!gaveUp) {
      return { color: 'bg-yellow-500', text: '연결 중', detail: '' };
    }

    return {
      color: 'bg-red-500',
      text: '연결 끊김',
      detail: ''
    };
  };

  const status = getStatusInfo();

  return (
    <div className="flex items-center gap-2" role="status" aria-live="polite">
      <span className={`w-2 h-2 rounded-full ${status.color} ${isReconnecting ? 'animate-pulse' : ''}`} />
      <span className="text-xs text-crt-dim">{status.text}</span>
      {status.detail && (
        <span className="text-xs text-crt-dim">{status.detail}</span>
      )}
    </div>
  );
}
