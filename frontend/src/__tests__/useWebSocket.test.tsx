import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConnectionStatus } from '../components/ConnectionStatus';
import { useWebSocket } from '../hooks/useWebSocket';

// 열림·끊김을 테스트가 정하는 가짜 소켓
class FakeSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 3;
  static all: FakeSocket[] = [];
  readyState = FakeSocket.CONNECTING;
  onopen: () => void = () => {};
  onclose: () => void = () => {};
  constructor() {
    FakeSocket.all.push(this);
  }
  open() {
    this.readyState = FakeSocket.OPEN;
    this.onopen();
  }
  close() {
    this.readyState = FakeSocket.CLOSED;
    this.onclose();
  }
  send() {}
}

function Harness() {
  const ws = useWebSocket('ws://test');
  return (
    <>
      <ConnectionStatus {...ws} />
      <p>{ws.gaveUp ? '포기함' : '포기 안 함'}</p>
    </>
  );
}

describe('실시간 연결 상태', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.spyOn(console, 'log').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
    FakeSocket.all = [];
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('처음 연결하는 동안은 끊김이 아니라 연결 중으로 보인다', () => {
    render(<Harness />);
    expect(screen.getByText('연결 중')).toBeInTheDocument();
    act(() => FakeSocket.all[0].open());
    expect(screen.getByText('실시간')).toBeInTheDocument();
  });

  it('다시 연결을 시도하는 순간에도 끊김으로 바뀌지 않는다', () => {
    render(<Harness />);
    act(() => FakeSocket.all[0].close());
    act(() => { vi.advanceTimersByTime(1000); });
    expect(FakeSocket.all).toHaveLength(2);
    expect(screen.getByText('재연결 중')).toBeInTheDocument();
    expect(screen.getByText('포기 안 함')).toBeInTheDocument();
  });

  it('정해진 횟수를 모두 실패하면 그때 끊김으로 알린다', () => {
    render(<Harness />);
    for (let i = 0; i <= 10; i++) {
      act(() => FakeSocket.all.at(-1)?.close());
      act(() => { vi.advanceTimersByTime(1000 * 2 ** i); });
    }
    expect(screen.getByText('연결 끊김')).toBeInTheDocument();
    expect(screen.getByText('포기함')).toBeInTheDocument();
  });
});
