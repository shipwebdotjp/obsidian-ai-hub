import { Component, type ErrorInfo, type ReactNode } from "react";

interface RouteErrorBoundaryProps {
  children: ReactNode;
  /** Changes when the route changes so the boundary can recover on navigation. */
  resetKey?: string;
}

interface RouteErrorBoundaryState {
  hasError: boolean;
}

/**
 * Catch lazy route chunk loading or render failures so a transient network
 * error does not leave the whole application blank until manual reload.
 *
 * Navigation clears render-time errors. React.lazy caches a rejected import
 * promise, so retrying the same failed chunk requires the reload button.
 */
export default class RouteErrorBoundary extends Component<
  RouteErrorBoundaryProps,
  RouteErrorBoundaryState
> {
  state: RouteErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): RouteErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("Failed to load route", error, info);
  }

  componentDidUpdate(prevProps: RouteErrorBoundaryProps): void {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false });
    }
  }

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }
    return (
      <div
        role="alert"
        className="flex h-full items-center justify-center bg-slate-50 p-6"
      >
        <div className="max-w-md space-y-3 rounded-2xl bg-white p-6 text-center shadow">
          <h1 className="text-lg font-semibold text-slate-700">
            画面を読み込めませんでした
          </h1>
          <p className="text-sm text-slate-600">
            ページの読み込みに失敗しました。再読み込みしてください。
          </p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="cursor-pointer rounded bg-slate-900 px-4 py-2 text-sm text-white"
          >
            再読み込み
          </button>
        </div>
      </div>
    );
  }
}
