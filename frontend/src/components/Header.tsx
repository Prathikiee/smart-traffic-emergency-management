import { RefreshCw, Wifi, WifiOff } from "lucide-react";
import type { WsConnectionStatus } from "../services/wsClient";
import type { DataSourceMode, HealthStatus } from "../types/contracts";
import { formatDataSourceMode, formatTime } from "../utils/trafficHelpers";

interface HeaderProps {
  cityName: string;
  health: HealthStatus | null;
  mode: DataSourceMode;
  backendConnected: boolean;
  wsStatus: WsConnectionStatus;
  lastUpdated: Date | null;
  isRefreshing: boolean;
  onRefresh: () => void;
}

export function Header({
  cityName,
  health,
  mode,
  backendConnected,
  wsStatus,
  lastUpdated,
  isRefreshing,
  onRefresh,
}: HeaderProps) {
  const modeInfo = formatDataSourceMode(mode);

  const wsBadgeClass =
    wsStatus === "connected"
      ? "ok"
      : wsStatus === "connecting"
        ? "warn"
        : "error";

  return (
    <header className="top-header">
      <div className="header-left">
        <h1>
          AI-Powered Adaptive Traffic Management &amp; Emergency Vehicle Priority System
        </h1>
        <div className="header-meta">
          <span>Grid: {cityName}</span>
          <span>·</span>
          <span>
            Mode:{" "}
            <strong style={{ color: modeInfo.isDemo ? "#fcd34d" : "#6ee7b7" }}>
              {modeInfo.label}
            </strong>
          </span>
          {health && (
            <>
              <span>·</span>
              <span>v{health.version}</span>
            </>
          )}
          {lastUpdated && (
            <>
              <span>·</span>
              <span>Synced {formatTime(lastUpdated)}</span>
            </>
          )}
        </div>
      </div>

      <div className="header-controls">
        <span className={`status-pill ${backendConnected ? "ok" : "error"}`}>
          <span
            className={`dot ${backendConnected ? "pulse" : ""}`}
            style={{ backgroundColor: backendConnected ? "#10b981" : "#ef4444" }}
          />
          Backend: {backendConnected ? "Online" : "Unavailable"}
        </span>

        <span className={`status-pill ${wsBadgeClass}`}>
          {wsStatus === "connected" ? <Wifi size={13} /> : <WifiOff size={13} />}
          WS: {wsStatus}
        </span>

        <button
          type="button"
          className="btn-refresh"
          onClick={onRefresh}
          disabled={isRefreshing}
          title="Refresh state from backend"
        >
          <RefreshCw size={14} className={isRefreshing ? "spin" : ""} />
          {isRefreshing ? "Syncing..." : "Refresh"}
        </button>
      </div>
    </header>
  );
}
