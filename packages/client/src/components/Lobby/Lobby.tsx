import { useState } from 'react';
import type { GameSession } from '../../connection/useGameSession';
import type { LocalGameControls } from '../../localGame/useLocalGame';
import { THINK_TIMES } from '../../localGame/storage';
import styles from './Lobby.module.css';

// In development the game server runs beside Vite, so a phone that opened this page by
// the computer's LAN address finds the game at that same address. The built page is
// served by the game server itself; browsers allow only wss:// from an https:// page.
const DEFAULT_SERVER = import.meta.env.DEV
  ? `ws://${window.location.hostname}:3001`
  : `${window.location.protocol === 'https:' ? 'wss' : 'ws'}://${window.location.host}`;

export interface LobbyProps {
  session: GameSession;
  local: LocalGameControls;
}

export function Lobby({ session, local }: LobbyProps) {
  const [name, setName] = useState('');
  const [server, setServer] = useState(DEFAULT_SERVER);
  const [joinId, setJoinId] = useState('');

  const { info, connectAndCreate, connectAndJoin } = session;
  const { settings, changeSettings } = local;

  const handleCreate = () => {
    if (!name.trim()) return;
    connectAndCreate(server.trim() || DEFAULT_SERVER, name.trim());
  };

  const handleJoin = () => {
    if (!name.trim() || !joinId.trim()) return;
    connectAndJoin(server.trim() || DEFAULT_SERVER, name.trim(), joinId.trim());
  };

  return (
    <div className={styles.lobby}>
      <div className={styles.card}>
        <h1 className={styles.title}>Splendor Duel</h1>
        <div className={styles.subtitle}>
          Play the AI on this device, or a friend online
        </div>

        <div className={styles.aiPanel}>
          <div className={styles.field}>
            <label id="first-player">Who goes first</label>
            <div className={styles.choice} role="group" aria-labelledby="first-player">
              {[true, false].map(humanFirst => (
                <button
                  key={String(humanFirst)}
                  aria-pressed={settings.humanFirst === humanFirst}
                  onClick={() => changeSettings({ humanFirst })}
                >
                  {humanFirst ? 'You' : 'The AI'}
                </button>
              ))}
            </div>
          </div>
          <div className={styles.field}>
            <label htmlFor="think-time">AI thinking time per decision</label>
            <select
              id="think-time"
              value={settings.thinkMs}
              onChange={e => changeSettings({ thinkMs: Number(e.target.value) })}
            >
              {THINK_TIMES.map(ms => (
                <option key={ms} value={ms}>{ms / 1000} seconds</option>
              ))}
            </select>
          </div>
          <div className={styles.actions}>
            {local.saved && <button className="primary" onClick={local.resume}>Continue game</button>}
            <button className={local.saved ? '' : 'primary'} onClick={local.start}>
              {local.saved ? 'New game' : 'Play the AI'}
            </button>
          </div>
        </div>
        <div className={styles.divider} />

        <div className={styles.field}>
          <label>Your name</label>
          <input
            type="text"
            value={name}
            onChange={e => setName(e.target.value)}
            placeholder="Player"
            maxLength={50}
          />
        </div>
        <div className={styles.field}>
          <label>Server URL</label>
          <input
            type="text"
            inputMode="url"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            value={server}
            onChange={e => setServer(e.target.value)}
          />
        </div>

        {info.status === 'waiting_for_opponent' && info.sessionId ? (
          <>
            <div className={styles.status}>Waiting for opponent to join...</div>
            <div>
              <div style={{ fontSize: 11, color: 'var(--text-dim)', textAlign: 'center', marginBottom: 4 }}>
                SESSION ID — share with your opponent
              </div>
              <div className={styles.sessionId}>{info.sessionId}</div>
            </div>
          </>
        ) : (
          <>
            <div className={styles.actions}>
              <button
                className="primary"
                onClick={handleCreate}
                disabled={!name.trim() || info.status === 'connecting'}
              >
                Create online game
              </button>
            </div>
            <div className={styles.divider} />
            <div className={styles.field}>
              <label>Join existing session</label>
              <div className={styles.joinRow}>
                <input
                  type="text"
                  inputMode="numeric"
                  autoComplete="off"
                  value={joinId}
                  onChange={e => setJoinId(e.target.value)}
                  placeholder="4-digit session ID"
                  maxLength={4}
                />
                <button
                  onClick={handleJoin}
                  disabled={!name.trim() || !joinId.trim() || info.status === 'connecting'}
                >
                  Join
                </button>
              </div>
            </div>
          </>
        )}

        {info.errorMessage && (
          <div className={styles.error}>{info.errorMessage}</div>
        )}
        {info.status === 'connecting' && (
          <div className={styles.status}>Connecting...</div>
        )}
        {info.status === 'reconnecting' && (
          <div className={styles.status}>Reconnecting to your game...</div>
        )}
        {info.status === 'opponent_disconnected' && (
          <div className={styles.error}>Opponent disconnected.</div>
        )}
      </div>
    </div>
  );
}
