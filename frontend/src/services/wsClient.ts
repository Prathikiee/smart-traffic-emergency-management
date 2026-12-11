import type { WsMessage } from "../types/contracts";

export type WsHandler = (message: WsMessage) => void;
export type WsConnectionStatus = "connecting" | "connected" | "disconnected" | "error";

export interface WsClientOptions {
  onMessage: WsHandler;
  onStatusChange?: (status: WsConnectionStatus) => void;
  reconnectDelayMs?: number;
  maxReconnectDelayMs?: number;
  staleTimeoutMs?: number;
}

export function connectDashboardSocket(
  onMessageOrOptions: WsHandler | WsClientOptions
): () => void {
  const options: WsClientOptions =
    typeof onMessageOrOptions === "function"
      ? { onMessage: onMessageOrOptions }
      : onMessageOrOptions;

  const {
    onMessage,
    onStatusChange,
    reconnectDelayMs = 3000,
    maxReconnectDelayMs = 15000,
    staleTimeoutMs = 45000,
  } = options;

  let socket: WebSocket | null = null;
  let reconnectTimer: number | null = null;
  let staleTimer: number | null = null;
  let keepaliveTimer: number | null = null;
  let closedIntentionally = false;
  let attemptCount = 0;

  const clearTimers = () => {
    if (reconnectTimer !== null) {
      window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (staleTimer !== null) {
      window.clearTimeout(staleTimer);
      staleTimer = null;
    }
    if (keepaliveTimer !== null) {
      window.clearInterval(keepaliveTimer);
      keepaliveTimer = null;
    }
  };

  const resetStaleWatchdog = () => {
    if (staleTimer !== null) {
      window.clearTimeout(staleTimer);
    }
    if (staleTimeoutMs <= 0) return;
    staleTimer = window.setTimeout(() => {
      if (!closedIntentionally && socket && socket.readyState === WebSocket.OPEN) {
        try {
          socket.send("ping");
        } catch {
          socket.close();
        }
      }
    }, staleTimeoutMs);
  };

  const connect = () => {
    if (closedIntentionally) return;
    onStatusChange?.("connecting");

    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/ws/dashboard`;
    const activeSocket = new WebSocket(wsUrl);
    socket = activeSocket;

    activeSocket.onopen = () => {
      if (closedIntentionally || socket !== activeSocket) return;
      attemptCount = 0;
      onStatusChange?.("connected");
      resetStaleWatchdog();
      if (keepaliveTimer !== null) {
        window.clearInterval(keepaliveTimer);
      }
      keepaliveTimer = window.setInterval(() => {
        if (!closedIntentionally && socket === activeSocket && activeSocket.readyState === WebSocket.OPEN) {
          try {
            activeSocket.send("keepalive");
          } catch {
            // Let onclose handle reconnect cleanly
          }
        }
      }, 25000);
    };

    activeSocket.onmessage = (event) => {
      if (closedIntentionally || socket !== activeSocket) return;
      resetStaleWatchdog();
      try {
        const parsed = JSON.parse(event.data) as WsMessage;
        if (!parsed || typeof parsed.event !== "string") return;
        onMessage(parsed);
      } catch {
        // Ignore malformed frames
      }
    };

    activeSocket.onerror = () => {
      if (closedIntentionally || socket !== activeSocket) return;
      onStatusChange?.("error");
    };

    activeSocket.onclose = () => {
      if (socket === activeSocket) {
        clearTimers();
        socket = null;
      }
      if (closedIntentionally) {
        onStatusChange?.("disconnected");
        return;
      }
      onStatusChange?.("disconnected");
      const delay = Math.min(maxReconnectDelayMs, reconnectDelayMs * 2 ** Math.min(attemptCount, 3));
      attemptCount += 1;
      reconnectTimer = window.setTimeout(connect, delay);
    };
  };

  connect();

  return () => {
    closedIntentionally = true;
    clearTimers();
    if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
      socket.close();
    }
    socket = null;
  };
}
