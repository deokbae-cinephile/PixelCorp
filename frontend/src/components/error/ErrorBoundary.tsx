import { Component } from 'react';
import type { ErrorInfo, ReactNode } from 'react';

interface Props {
  children: ReactNode;
  fallback?: (error: Error, retry: () => void) => ReactNode;
}

interface State {
  hasError: boolean;
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    console.error('[ErrorBoundary]', error, errorInfo);
  }

  private handleRetry = () => {
    this.setState({ hasError: false, error: null });
  };

  render() {
    if (this.state.hasError) {
      const { error } = this.state;

      if (this.props.fallback) {
        return this.props.fallback(error ?? new Error('알 수 없는 오류'), this.handleRetry);
      }

      return (
        <div className="error-boundary" role="alert">
          <h2>문제가 발생했습니다</h2>
          <p>{error?.message ?? '알 수 없는 오류가 발생했습니다'}</p>
          <button type="button" onClick={this.handleRetry}>
            다시 시도
          </button>
        </div>
      );
    }

    return this.props.children;
  }
}
