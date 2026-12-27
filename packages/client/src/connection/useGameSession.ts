import { useCallback, useEffect, useRef, useState } from 'react';
import type { Action, PlayerId } from '@splendor-duel/game-engine';
import type { ClientGameState, ClientMessage, ServerMessage } from '@splendor-duel/protocol';

export type ConnectionStatus =
  | 'disconnected'
  | 'connecting'
  | 'awaiting_session'   // connected but no session yet
  | 'waiting_for_opponent'
  | 'reconnecting'       // connection lost; reclaiming our seat
  | 'in_game'
  | 'game_over'
  | 'opponent_disconnected'
  | 'error';

export interface SessionInfo {
  status: ConnectionStatus;
  sessionId: string | null;
  playerId: PlayerId | null;
  playerName: string;
  opponentName: string | null;
  state: ClientGameState | null;
  canUndo: boolean;
  errorMessage: string | null;
}

const INITIAL: SessionInfo = {
  status: 'disconnected',
  sessionId: null,
  playerId: null,
  playerName: '',
  opponentName: null,
  state: null,
  canUndo: false,
  errorMessage: null,
};

export interface GameSession {
  info: SessionInfo;
  /** Reclaim this tab's stored seat; false when there is nothing stored. */
  resume: () => boolean;
  /** Connect and create a session as soon as the socket is open. */
  connectAndCreate: (url: string, playerName: string) => void;
  /** Connect and join an existing session as soon as the socket is open. */
  connectAndJoin: (url: string, playerName: string, sessionId: string) => void;
  dispatch: (action: Action) => void;
  undo: () => void;
  reset: () => void;
}

/** A game in progress as the table needs it, whoever runs it. */
export type TableSession = Pick<GameSession, 'info' | 'dispatch' | 'undo' | 'reset'> & {
  /** Shown while it is the opponent's turn. */
  waitingHint?: string;
};

type Intent =
  | { kind: 'create' }
  | { kind: 'join'; sessionId: string }
  | { kind: 'reconnect'; sessionId: string; reconnectToken: string };

/**
 * Where a seat's reconnect credentials live across a reload.
 *
 * sessionStorage rather than localStorage: the credential is scoped to one tab,
 * which is what a seat is. In localStorage a second tab would pick up the same
 * token and the two would fight over the seat.
 */
const RESUME_KEY = 'splendor-duel:resume';

interface ResumeRecord {
  url: string;
  sessionId: string;
  reconnectToken: string;
  playerName: string;
}

function readResume(): ResumeRecord | null {
  try {
    const raw = sessionStorage.getItem(RESUME_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<ResumeRecord>;
    if (!parsed.url || !parsed.sessionId || !parsed.reconnectToken) return null;
    return {
      url: parsed.url,
      sessionId: parsed.sessionId,
      reconnectToken: parsed.reconnectToken,
      playerName: parsed.playerName ?? '',
    };
  } catch {
    // Private browsing and blocked storage both throw here. Losing the ability
    // to resume is not worth failing the whole connection over.
    return null;
  }
}

function writeResume(record: ResumeRecord): void {
  try {
    sessionStorage.setItem(RESUME_KEY, JSON.stringify(record));
  } catch { /* storage unavailable; resume is a convenience, not a requirement */ }
}

function clearResume(): void {
  try {
    sessionStorage.removeItem(RESUME_KEY);
  } catch { /* as above */ }
}

/** How long the server may stay silent, when a reply is due, before we redial. */
const REPLY_TIMEOUT_MS = 5_000;
const RETRY_DELAY_MS = 2_000;

export function useGameSession(): GameSession {
  const [info, setInfo] = useState<SessionInfo>(INITIAL);
  const wsRef = useRef<WebSocket | null>(null);
  /** Armed when a reply is due. Any message disarms it. */
  const replyTimerRef = useRef<ReturnType<typeof setTimeout>>();
  const retryTimerRef = useRef<ReturnType<typeof setTimeout>>();
  /** Declares the current socket dead. */
  const onLostRef = useRef<() => void>(() => {});
  // handleMessage is captured by closure inside the WS event listener; keep it
  // in a ref so any future additions that read state-from-closure stay correct.
  const handleMessageRef = useRef<(msg: ServerMessage) => void>(() => {});

  const handleMessage = useCallback((msg: ServerMessage) => {
    setInfo(prev => {
      switch (msg.type) {
        case 'SESSION_CREATED':
          return {
            ...prev,
            status: 'waiting_for_opponent',
            sessionId: msg.sessionId,
            playerId: msg.playerId,
            errorMessage: null,
          };
        case 'SESSION_RESUMED':
          return {
            ...prev,
            // No opponent name means nobody has joined yet: still in the lobby.
            status: msg.state.phase === 'game_over' ? 'game_over'
              : msg.opponentName === null ? 'waiting_for_opponent' : 'in_game',
            sessionId: msg.sessionId,
            playerId: msg.playerId,
            // A held state would put the table up before there is a game.
            state: msg.opponentName === null ? null : msg.state,
            canUndo: msg.canUndo,
            opponentName: msg.opponentName,
            errorMessage: msg.opponentConnected || msg.opponentName === null ? null : 'Opponent is disconnected.',
          };
        case 'OPPONENT_RECONNECTED':
          return { ...prev, status: 'in_game', errorMessage: null };
        case 'SESSION_JOINED':
          return {
            ...prev,
            status: 'in_game',
            sessionId: msg.sessionId,
            playerId: msg.playerId,
            state: msg.state,
            canUndo: msg.canUndo,
            errorMessage: null,
          };
        case 'GAME_STARTED':
          return {
            ...prev,
            status: 'in_game',
            state: msg.state,
            canUndo: msg.canUndo,
            opponentName: msg.opponentName,
            errorMessage: null,
          };
        case 'STATE_UPDATE': {
          const newStatus: ConnectionStatus = msg.state.phase === 'game_over' ? 'game_over' : 'in_game';
          return {
            ...prev,
            status: newStatus,
            state: msg.state,
            canUndo: msg.canUndo,
            errorMessage: null,
          };
        }
        case 'OPPONENT_DISCONNECTED':
          return { ...prev, status: 'opponent_disconnected' };
        case 'ERROR':
          return { ...prev, errorMessage: msg.message };
        case 'PONG':
          return prev;
        default:
          return prev;
      }
    });
  }, []);

  // Keep the ref pointing at the latest handler.
  useEffect(() => {
    handleMessageRef.current = handleMessage;
  }, [handleMessage]);

  const sendRaw = useCallback((ws: WebSocket, msg: ClientMessage) => {
    if (ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(msg));
    }
  }, []);

  /** Drops the current socket. Its late events are ignored: see isCurrent. */
  const disconnect = useCallback(() => {
    clearTimeout(replyTimerRef.current);
    clearTimeout(retryTimerRef.current);
    const ws = wsRef.current;
    wsRef.current = null;
    try { ws?.close(); } catch { /* noop */ }
  }, []);

  const connect = useCallback((url: string, playerName: string, intent: Intent) => {
    disconnect();
    setInfo(prev => intent.kind === 'reconnect'
      ? { ...prev, status: 'reconnecting', playerName, errorMessage: null }
      : { ...INITIAL, status: 'connecting', playerName });
    const ws = new WebSocket(url);
    wsRef.current = ws;
    const isCurrent = () => wsRef.current === ws;

    // The connection is gone. With a seat to reclaim, keep trying for it.
    const onLost = () => {
      if (!isCurrent()) return;
      disconnect();
      const record = readResume();
      if (record) {
        setInfo(prev => ({ ...prev, status: 'reconnecting', errorMessage: null }));
        retryTimerRef.current = setTimeout(() => reconnectTo(record), RETRY_DELAY_MS);
      } else {
        setInfo(prev => prev.status === 'game_over' ? prev : { ...prev, status: 'disconnected' });
      }
    };
    const reconnectTo = (record: ResumeRecord) =>
      connect(record.url, record.playerName, { kind: 'reconnect', ...record });

    onLostRef.current = onLost;
    if (intent.kind === 'reconnect') {
      replyTimerRef.current = setTimeout(onLost, REPLY_TIMEOUT_MS);
    }

    ws.addEventListener('open', () => {
      if (!isCurrent()) return;
      if (intent.kind === 'reconnect') {
        sendRaw(ws, {
          type: 'RECONNECT_SESSION',
          sessionId: intent.sessionId,
          reconnectToken: intent.reconnectToken,
        });
        return;
      }
      setInfo(prev => ({ ...prev, status: 'awaiting_session' }));
      if (intent.kind === 'create') {
        sendRaw(ws, { type: 'CREATE_SESSION', playerName });
      } else {
        sendRaw(ws, { type: 'JOIN_SESSION', sessionId: intent.sessionId, playerName });
      }
    });

    // 'close' always follows, and decides whether to retry.
    ws.addEventListener('error', () => {
      if (!isCurrent()) return;
      setInfo(prev => ({ ...prev, errorMessage: 'Connection failed' }));
    });

    ws.addEventListener('close', onLost);

    ws.addEventListener('message', (ev) => {
      if (!isCurrent()) return;
      clearTimeout(replyTimerRef.current);

      let msg: ServerMessage;
      try {
        msg = JSON.parse(ev.data as string) as ServerMessage;
      } catch {
        return;
      }

      // Persisting the seat credential is a side effect, so it happens here
      // rather than inside the state updater, which React may run twice.
      if (msg.type === 'SESSION_CREATED' || msg.type === 'SESSION_JOINED') {
        writeResume({
          url,
          sessionId: msg.sessionId,
          reconnectToken: msg.reconnectToken,
          playerName,
        });
      }
      // A finished game cannot be rejoined, so stop advertising a seat in it.
      if ((msg.type === 'STATE_UPDATE' || msg.type === 'SESSION_RESUMED') && msg.state.phase === 'game_over') {
        clearResume();
      }
      if (msg.type === 'SEAT_TAKEN') {
        disconnect();
        setInfo({ ...INITIAL, playerName, errorMessage: 'This game was opened in another tab.' });
        return;
      }
      // The seat we held was refused (expired session, or the grace period
      // lapsed); drop it so we do not keep retrying.
      if (msg.type === 'ERROR' && readResume() && /reconnect token|Session not found/i.test(msg.message)) {
        clearResume();
        disconnect();
        setInfo({ ...INITIAL, playerName, errorMessage: 'That game is no longer available.' });
        return;
      }

      handleMessageRef.current(msg);
    });
  }, [sendRaw, disconnect]);

  const connectAndCreate = useCallback((url: string, playerName: string) => {
    clearResume();
    connect(url, playerName, { kind: 'create' });
  }, [connect]);

  const connectAndJoin = useCallback((url: string, playerName: string, sessionId: string) => {
    clearResume();
    connect(url, playerName, { kind: 'join', sessionId });
  }, [connect]);

  /**
   * Reclaims the seat stored for this tab, if there is one.
   *
   * Returns false when there is nothing to resume, so the caller can fall
   * through to showing the lobby.
   */
  const resume = useCallback((): boolean => {
    const record = readResume();
    if (!record) return false;
    connect(record.url, record.playerName, {
      kind: 'reconnect',
      sessionId: record.sessionId,
      reconnectToken: record.reconnectToken,
    });
    return true;
  }, [connect]);

  const dispatch = useCallback((action: Action) => {
    const ws = wsRef.current;
    if (ws) sendRaw(ws, { type: 'DISPATCH_ACTION', action });
    // Optimistically clear any prior error — the user is acting again, so the
    // stale error is no longer meaningful. The server's response will replace
    // it (with a new ERROR or with a STATE_UPDATE that already clears it).
    setInfo(prev => prev.errorMessage ? { ...prev, errorMessage: null } : prev);
  }, [sendRaw]);

  const undo = useCallback(() => {
    const ws = wsRef.current;
    if (ws) sendRaw(ws, { type: 'UNDO_TURN' });
  }, [sendRaw]);

  const reset = useCallback(() => {
    disconnect();
    // Leaving deliberately: do not resume back into the game on the next load.
    clearResume();
    setInfo(INITIAL);
  }, [disconnect]);

  // Resume on mount, so a reload lands back at the table instead of the lobby.
  // StrictMode's extra mount in development tears the first socket down and
  // dials again.
  useEffect(() => {
    resume();
    return disconnect;
  }, [resume, disconnect]);

  /**
   * Phones suspend a page when the screen locks or another app opens, which
   * kills the socket, sometimes without a close event. On return, redial at once
   * if it is known to be gone; if it claims to be open, make it prove so.
   */
  useEffect(() => {
    const onReturn = () => {
      if (document.visibilityState !== 'visible' || !readResume()) return;
      const ws = wsRef.current;
      if (ws?.readyState === WebSocket.OPEN) {
        sendRaw(ws, { type: 'PING' });
        clearTimeout(replyTimerRef.current);
        replyTimerRef.current = setTimeout(() => onLostRef.current(), REPLY_TIMEOUT_MS);
      } else {
        resume();
      }
    };
    document.addEventListener('visibilitychange', onReturn);
    window.addEventListener('online', onReturn);
    return () => {
      document.removeEventListener('visibilitychange', onReturn);
      window.removeEventListener('online', onReturn);
    };
  }, [resume, sendRaw]);

  return { info, resume, connectAndCreate, connectAndJoin, dispatch, undo, reset };
}
