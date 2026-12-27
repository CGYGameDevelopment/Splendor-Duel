import express from 'express';
import cors from 'cors';
import http from 'http';
import path from 'path';
import WebSocket, { WebSocketServer } from 'ws';
import type { PlayerId } from '@splendor-duel/game-engine';
import { decodeWireMessage } from '@splendor-duel/protocol';
import type { ClientMessage } from '@splendor-duel/protocol';
import {
  createSession,
  joinSession,
  reconnectSession,
  dispatchAction,
  undoTurn,
  handleDisconnect,
  listSessions,
} from './sessionManager';

const PORT = process.env.PORT ? parseInt(process.env.PORT, 10) : 3001;

// ─── HTTP ─────────────────────────────────────────────────────────────────────

const app = express();
app.use(cors());
app.use(express.json());

/** List open sessions (lobby). */
app.get('/sessions', (_req, res) => {
  res.json(listSessions());
});

/** Health check. */
app.get('/health', (_req, res) => {
  res.json({ ok: true });
});

/**
 * The built browser client, if there is one, so that a single address (such as a
 * tunnel's) serves both the page and the game.
 */
app.use(express.static(path.resolve(__dirname, '../../client/dist')));

// ─── WebSocket ────────────────────────────────────────────────────────────────

const server = http.createServer(app);
const wss = new WebSocketServer({ server });

const RATE_LIMIT_WINDOW_MS = 1000;
const RATE_LIMIT_MAX_MESSAGES = 20;

wss.on('connection', (ws: WebSocket) => {
  let sessionId: string | null = null;
  let playerId: PlayerId | null = null;

  // Per-connection rate limiting
  let messageTimestamps: number[] = [];

  ws.on('message', (data) => {
    const now = Date.now();
    messageTimestamps = messageTimestamps.filter(t => now - t < RATE_LIMIT_WINDOW_MS);
    if (messageTimestamps.length >= RATE_LIMIT_MAX_MESSAGES) {
      ws.send(JSON.stringify({ type: 'ERROR', message: 'Rate limit exceeded' }));
      return;
    }
    messageTimestamps.push(now);

    let msg: ClientMessage;
    try {
      msg = JSON.parse(decodeWireMessage(data)) as ClientMessage;
    } catch {
      ws.send(JSON.stringify({ type: 'ERROR', message: 'Malformed JSON' }));
      return;
    }

    switch (msg.type) {
      case 'CREATE_SESSION': {
        const newSessionId = createSession(msg.playerName, ws);
        if (newSessionId !== null) {
          sessionId = newSessionId;
          playerId = 0;
        }
        break;
      }
      case 'JOIN_SESSION': {
        const pid = joinSession(msg.sessionId, msg.playerName, ws);
        if (pid !== null) {
          sessionId = msg.sessionId;
          playerId = pid;
        }
        break;
      }
      case 'RECONNECT_SESSION': {
        const pid = reconnectSession(msg.sessionId, msg.reconnectToken, ws);
        if (pid !== null) {
          sessionId = msg.sessionId;
          playerId = pid;
        }
        break;
      }
      case 'DISPATCH_ACTION': {
        if (sessionId === null || playerId === null) {
          ws.send(JSON.stringify({ type: 'ERROR', message: 'Not in a session' }));
          return;
        }
        dispatchAction(sessionId, playerId, msg.action, ws);
        break;
      }
      case 'UNDO_TURN': {
        if (sessionId === null || playerId === null) {
          ws.send(JSON.stringify({ type: 'ERROR', message: 'Not in a session' }));
          return;
        }
        undoTurn(sessionId, playerId, ws);
        break;
      }
      case 'PING': {
        ws.send(JSON.stringify({ type: 'PONG' }));
        break;
      }
    }
  });

  ws.on('close', () => {
    if (sessionId !== null && playerId !== null) {
      handleDisconnect(sessionId, playerId, ws);
    }
  });

  ws.on('error', (err: Error) => {
    console.error(`WebSocket error (session=${sessionId ?? 'none'}, player=${playerId ?? 'none'}): ${err.message}`);
  });
});

// ─── Start ────────────────────────────────────────────────────────────────────

server.listen(PORT, () => {
  console.log(`Splendor Duel server listening on http://localhost:${PORT}`);
  console.log(`WebSocket endpoint: ws://localhost:${PORT}`);
});
