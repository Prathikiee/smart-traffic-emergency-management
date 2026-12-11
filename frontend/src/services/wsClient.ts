import type { WsMessage } from "../types/contracts";

export type WsHandler = (message: WsMessage) => void;

export function connectDashboardSocket(onMessage: WsHandler): () => void {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${protocol}//${window.location.host}/ws/dashboard`;
  const socket = new WebSocket(wsUrl);

  socket.onmessage = (event) => {
    try {
      const parsed = JSON.parse(event.data) as WsMessage;
      onMessage(parsed);
    } catch {
      // Ignore malformed frames in scaffold mode
    }
  };

  return () => socket.close();
}
