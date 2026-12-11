import type { WsMessage } from "../types/contracts";

export type WsHandler = (message: WsMessage) => void;
export type WsConnectionStatus = "connecting" | "connected" | "disconnected" | "error";

export interface WsClientOptions {
  onMessage: WsHandler;
  onStatusChange?: (status: WsConnectionStatus) => void;
  reconnectDelayMs?: number;
}

export function connectDashboardSocket(
  onMessageOrOptions: WsHandler | WsClientOptions
): () => void {
  const options: WsClientOptions =
    typeof onMessageOrOptions === "function"
      ? { onMessage: onMessageOrOptions }
      : onMessageOrOptions;

  const { onMessage, onStatusChange, reconnectDelayMs = 4000 } = options;

  let socket: WebSocket | null = null;
  let reconnectTimer: number | null = null;
  let closedIntentionally = false;

  const connect = () => {
    if (closedIntentionally) return;
    onStatusChange?.("connecting");

    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/ws/dashboard`;
    socket = new WebSocket(wsUrl);

    socket.onopen = () => {
      onStatusChange?.("connected");
    };

    socket.onmessage = (event) => {
      try {
        const parsed = JSON.parse(event.data) as WsMessage;
        onMessage(parsed);
      } catch {
        // Ignore malformed frames
      }
    };

    socket.onerror = () => {
      onStatusChange?.("error");
    };

    socket.onclose = () => {
      if (closedIntentionally) {
        onStatusChange?.("disconnected");
        return;
      }
      onStatusChange?.("disconnected");
      reconnectTimer = window.setTimeout(connect, reconnectDelayMs);
    };
  };

  connect();

  return () => {
    closedIntentionally = true;
    if (reconnectTimer !== null) {
      window.clearTimeout(reconnectTimer);
    }
    if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
      socket.close();
    }
  };
}
