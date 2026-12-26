import {Component, type ErrorInfo, type ReactNode} from "react";

type Props = {
  onReturnToSettings?: () => void;
  resetKey?: string | number;
  children: ReactNode;
};

type State = {
  hasError: boolean;
};

export class ErrorBoundary extends Component<Props, State> {
  state: State = {hasError: false};

  static getDerivedStateFromError(): State {
    return {hasError: true};
  }

  componentDidUpdate(prevProps: Props) {
    if (this.state.hasError && this.props.resetKey !== prevProps.resetKey) {
      this.setState({hasError: false});
    }
  }

  componentDidCatch(error: Error, _info: ErrorInfo) {
    // Log only de-identified error name so draft/staff details are never exposed.
    console.error("UI render error:", error?.name || "Error");
  }

  private handleReturn = () => {
    this.setState({hasError: false});
    if (this.props.onReturnToSettings) {
      this.props.onReturnToSettings();
    } else {
      history.pushState(null, "", "/settings");
      window.dispatchEvent(new PopStateEvent("popstate"));
    }
  };

  render() {
    if (this.state.hasError) {
      return (
        <section role="alert" className="error-boundary-card">
          <h1>畫面發生非預期錯誤</h1>
          <p>
            目前的畫面無法正常顯示。若您正在使用未登入訪客模式，只要不重新整理頁面，您填寫的草稿與暫存排班結果仍保留在目前分頁中。
          </p>
          <div className="action-bar">
            <button type="button" onClick={this.handleReturn}>
              返回排班設定（不重新整理頁面）
            </button>
            <button type="button" className="btn-secondary" onClick={() => window.location.reload()}>
              重新整理頁面
            </button>
          </div>
        </section>
      );
    }
    return this.props.children;
  }
}
