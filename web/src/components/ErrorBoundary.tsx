import { Component, type ErrorInfo, type ReactNode } from 'react';

interface ErrorBoundaryProps {
  children: ReactNode;
}

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      errorMessage: error?.message || 'An unexpected rendering error occurred.',
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('[Formline ErrorBoundary]', error, info.componentStack);
  }

  handleReload = (): void => {
    if (typeof window !== 'undefined' && window.location) {
      window.location.reload();
    }
  };

  render(): ReactNode {
    if (this.state.hasError) {
      return (
        <div
          role="alert"
          data-testid="app-error-boundary"
          className="flex min-h-screen items-center justify-center bg-[var(--canvas)] px-4 py-12 text-[var(--ink)]"
        >
          <div className="w-full max-w-md rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-6 text-center shadow-sm">
            <h1 className="font-display text-xl font-bold uppercase tracking-wide text-[var(--ink)]">
              Something went wrong
            </h1>
            <p className="mt-2 text-xs leading-relaxed text-[var(--ink-muted)]">
              Formline ran into a display error. Reload to restore the racecard and results view.
            </p>
            {this.state.errorMessage && (
              <p className="mt-2 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2.5 py-1.5 font-mono text-[11px] text-[var(--ink-muted)]">
                {this.state.errorMessage}
              </p>
            )}
            <button
              type="button"
              onClick={this.handleReload}
              className="mt-4 inline-flex min-h-[40px] items-center justify-center rounded-md bg-[var(--brand-petrol-btn)] px-4 text-xs font-semibold text-white transition hover:opacity-90"
            >
              Reload Formline
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
