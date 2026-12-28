import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { randomSeed } from '@splendor-duel/game-engine';
import type { Action } from '@splendor-duel/game-engine';
import { toClientState } from '@splendor-duel/protocol';
import { chooseAction } from '../ai/chooseAction';
import { openWorkerPool } from '../ai/workerPool';
import type { WorkerPool } from '../ai/workerPool';
import type { TableSession } from '../connection/useGameSession';
import { botSituation, canUndo, isBotsTurn, newLocalGame, play, undo } from './game';
import { readGame, readSettings, writeGame, writeSettings } from './storage';
import type { AiSettings } from './storage';

/** Guesses at the hidden cards per decision, shared out over the workers. */
const WORLDS = 16;
/** Bounds the memory a long think can take. */
const MAX_ROUNDS = 2048;
/** So that the bot's forced and obvious moves can be followed. */
const MIN_MS_PER_MOVE = 400;

export interface LocalGameControls {
  settings: AiSettings;
  changeSettings: (change: Partial<AiSettings>) => void;
  /** Whether there is a game to go back to. */
  saved: boolean;
  /** Deals a new game, replacing any saved one. */
  start: () => void;
  resume: () => void;
  /** To the start screen, keeping the game. */
  leave: () => void;
  /** The game on the table, or null at the start screen. */
  session: TableSession | null;
}

const pause = (ms: number) => new Promise(resolve => { setTimeout(resolve, ms); });

/** A game against the AI on this device. The bot only plays while `active`. */
export function useLocalGame(active: boolean): LocalGameControls {
  const [game, setGame] = useState(readGame);
  // A reload goes straight back to the table.
  const [open, setOpen] = useState(game !== null);
  const [settings, setSettings] = useState(readSettings);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const pool = useRef<WorkerPool | null>(null);

  useEffect(() => writeGame(game), [game]);
  useEffect(() => writeSettings(settings), [settings]);

  // Workers live as long as there is a game on the table. They start with it,
  // so that the download is under way during the human's first turn.
  const playing = active && open && game !== null;
  useEffect(() => {
    if (!playing) return;
    const opened = openWorkerPool(WORLDS);
    pool.current = opened;
    opened.ready.then(() => setLoaded(true), () => { /* reported when the bot is to move */ });
    return () => {
      opened.close();
      pool.current = null;
      setLoaded(false);
    };
  }, [playing]);

  const { thinkMs } = settings;
  useEffect(() => {
    if (!playing || !isBotsTurn(game) || !pool.current) return;
    const { ready } = pool.current;
    const aborter = new AbortController();
    const think = async () => {
      const searchers = await ready;
      const effort = { worlds: WORLDS, rounds: MAX_ROUNDS, ms: thinkMs };
      const [action] = await Promise.all([
        chooseAction(searchers, botSituation(game), effort, randomSeed(), aborter.signal),
        pause(MIN_MS_PER_MOVE),
      ]);
      if (aborter.signal.aborted) return;
      const result = action && play(game, action);
      if (!result?.ok) throw new Error(result ? result.reason : 'it found no move');
      setGame(result.game);
    };
    think().catch((reason: unknown) => {
      if (aborter.signal.aborted) return;
      const message = reason instanceof Error ? reason.message : String(reason);
      setError(`The AI stopped (${message}). Your game is saved: reload the page to go on.`);
    });
    return () => aborter.abort();
  }, [playing, game, thinkMs]);

  const dispatch = useCallback((action: Action) => {
    if (!game || isBotsTurn(game)) return;
    const result = play(game, action);
    setError(result.ok ? null : result.reason);
    if (result.ok) setGame(result.game);
  }, [game]);

  const undoTurn = useCallback(() => {
    setGame(current => current && undo(current));
    setError(null);
  }, []);

  const finish = useCallback(() => {
    setGame(null);
    setOpen(false);
  }, []);

  const start = useCallback(() => {
    setError(null);
    setGame(newLocalGame(settings.humanFirst ? 0 : 1));
    setOpen(true);
  }, [settings.humanFirst]);

  const session = useMemo((): TableSession | null => game && open ? {
    info: {
      status: game.now.state.phase === 'game_over' ? 'game_over' : 'in_game',
      sessionId: null,
      playerId: game.human,
      playerName: 'You',
      opponentName: 'AI',
      state: toClientState(game.now.state, game.human),
      canUndo: canUndo(game),
      errorMessage: error,
    },
    waitingHint: loaded ? 'The AI is thinking...' : 'Loading the AI...',
    dispatch,
    undo: undoTurn,
    reset: finish,
  } : null, [game, open, error, loaded, dispatch, undoTurn, finish]);

  return {
    settings,
    changeSettings: change => setSettings(current => ({ ...current, ...change })),
    saved: game !== null,
    start,
    resume: () => setOpen(true),
    leave: () => setOpen(false),
    session,
  };
}
