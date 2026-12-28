import { useEffect, useMemo, useRef, useState } from 'react';
import type { Action, BoardCell, GemColor, TokenColor } from '@splendor-duel/game-engine';
import { TOKEN_COLORS } from '@splendor-duel/game-engine';
import type { TableSession } from '../../connection/useGameSession';
import { Board } from '../Board/Board';
import { Pyramid } from '../Pyramid/Pyramid';
import { PlayerArea } from '../PlayerArea/PlayerArea';
import { RoyalCards } from '../RoyalCards/RoyalCards';
import { TurnControls } from '../TurnControls/TurnControls';
import { WildAssignModal } from '../modals/WildAssignModal';
import { DiscardModal } from '../modals/DiscardModal';
import { RoyalChoiceModal } from '../modals/RoyalChoiceModal';
import { GameOver } from '../GameOver/GameOver';
import { useTokenSelection } from '../../selection/useTokenSelection';
import { buildLegalMovesIndex } from '../../actions/legalMovesIndex';
import styles from './Game.module.css';

export interface GameProps {
  session: TableSession;
  /** Offered when the game can be left and picked up again. */
  onLeave?: () => void;
}

/** Occupied cells that cannot be clicked, dimmed so the clickable ones stand out. */
function tokensOutside(board: readonly BoardCell[], clickable: ReadonlySet<number>): Set<number> {
  return new Set(board.flatMap((token, i) => (token && !clickable.has(i) ? [i] : [])));
}

export function Game({ session, onLeave }: GameProps) {
  const { info, dispatch, undo, reset, waitingHint } = session;
  const state = info.state;

  const myPlayerId = info.playerId;
  // Moves cannot be sent while the connection is down, so none are offered.
  const reconnecting = info.status === 'reconnecting';
  const isMyTurn = !reconnecting && state !== null && myPlayerId !== null && state.currentPlayer === myPlayerId;

  // Single legal-move computation per state — every component below reads this.
  const legal = useMemo(
    () => buildLegalMovesIndex(state, isMyTurn),
    [state, isMyTurn],
  );

  // Reset the token-pick selection only when the legal-move space actually
  // shifts (phase or active player change), not on every cosmetic STATE_UPDATE.
  const selectionResetKey = `${state?.phase ?? '-'}:${state?.currentPlayer ?? '-'}`;
  const tokenLines = isMyTurn && state?.phase === 'mandatory' ? legal.takeTokenLines : EMPTY_LINES;
  const tokenSelection = useTokenSelection(tokenLines, selectionResetKey);

  const [privilegeModeOn, setPrivilegeModeOn] = useState(false);

  // Reset privilege mode when phase changes away.
  useEffect(() => {
    if (state?.phase !== 'optional_privilege') setPrivilegeModeOn(false);
  }, [state?.phase]);

  // Auto-skip phases that have only no-op options. The 250ms delay gives the
  // user a moment to see the phase before it advances. If a STATE_UPDATE
  // arrives in that window, the effect's dependencies change and the cleanup
  // cancels the pending timer — so we never dispatch a stale skip action.
  useEffect(() => {
    if (!state || !isMyTurn) return;
    if (legal.all.length === 0) return;

    if (state.phase === 'optional_privilege' || state.phase === 'optional_replenish') {
      const onlySkips = legal.all.every(
        m => m.type === 'END_OPTIONAL_PHASE' || m.type === 'SKIP_TO_MANDATORY',
      );
      if (onlySkips && legal.endOptional) {
        const skip = legal.endOptional;
        const t = setTimeout(() => dispatch(skip), 250);
        return () => clearTimeout(t);
      }
    }

    if (state.phase === 'mandatory' && legal.all.length === 1 && legal.passMandatory) {
      const pass = legal.passMandatory;
      const t = setTimeout(() => dispatch(pass), 250);
      return () => clearTimeout(t);
    }
  }, [state, isMyTurn, legal, dispatch]);

  // On a phone the table is taller than the screen, so bring whatever has to be
  // tapped next into view. 'nearest' does nothing when it is already visible.
  const opponentRef = useRef<HTMLDivElement>(null);
  const boardRef = useRef<HTMLDivElement>(null);
  const pendingAbility = isMyTurn && state?.phase === 'resolve_ability' ? state.pendingAbility : null;
  useEffect(() => {
    const target =
      pendingAbility === 'Take' ? opponentRef.current
      : pendingAbility === 'Token' || privilegeModeOn ? boardRef.current
      : null;
    target?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, [pendingAbility, privilegeModeOn]);

  const cellInteraction = useMemo(() => {
    if (!state || !isMyTurn) return { clickable: new Set<number>(), dimmed: new Set<number>(), onClick: undefined };

    if (state.phase === 'mandatory') {
      return {
        clickable: tokenSelection.highlightable,
        dimmed: tokensOutside(state.board, tokenSelection.highlightable),
        onClick: tokenSelection.onCellClick,
      };
    }

    if (state.phase === 'optional_privilege' && privilegeModeOn) {
      const click = new Set<number>(legal.privilegeByCell.keys());
      return {
        clickable: click,
        dimmed: tokensOutside(state.board, click),
        onClick: (i: number) => {
          const move = legal.privilegeByCell.get(i);
          if (move) {
            dispatch(move);
            setPrivilegeModeOn(false);
          }
        },
      };
    }

    if (state.phase === 'resolve_ability' && state.pendingAbility === 'Token') {
      const click = new Set<number>(legal.takeBoardByCell.keys());
      return {
        clickable: click,
        dimmed: tokensOutside(state.board, click),
        onClick: (i: number) => {
          const move = legal.takeBoardByCell.get(i);
          if (move) dispatch(move);
        },
      };
    }

    return { clickable: new Set<number>(), dimmed: new Set<number>(), onClick: undefined };
  }, [state, isMyTurn, tokenSelection, privilegeModeOn, legal, dispatch]);

  if (!state || myPlayerId === null) {
    return <div style={{ padding: 24 }}>Loading game state...</div>;
  }

  const opponentId = (1 - myPlayerId) as 0 | 1;
  const myName = info.playerName || 'You';
  const oppName = info.opponentName || 'Opponent';

  const onBuyCard = (cardId: number) => {
    const moves = legal.purchaseByCard.get(cardId);
    if (!moves || moves.length === 0) return;
    // goldUsageCombinations returns the unique minimal allocation; pick the first.
    // If the engine ever returns multiple, this picks one arbitrarily — a future
    // UI affordance could let the user choose the gold split.
    dispatch(moves[0]);
  };

  const onReservePyramidCard = (cardId: number) => {
    const m = legal.reservePyramidByCard.get(cardId);
    if (m) dispatch(m);
  };

  const onReserveDeckTop = (source: 'deck_1' | 'deck_2' | 'deck_3') => {
    const m = legal.reserveDeckBySource.get(source);
    if (m) dispatch(m);
  };

  const onConfirmTake = () => {
    if (tokenSelection.action) {
      dispatch(tokenSelection.action);
      tokenSelection.clear();
    }
  };

  const onTakeOpponentToken = (color: TokenColor) => {
    const m = legal.takeOpponentByColor.get(color);
    if (m) dispatch(m);
  };

  const onAssignWild = (color: GemColor) => {
    const m = legal.assignWildByColor.get(color);
    if (m) dispatch(m);
  };

  const onDiscard = (color: TokenColor) => {
    const m = legal.discardByColor.get(color);
    if (m) dispatch(m);
  };

  const onChooseRoyal = (cardId: number) => {
    const m = legal.chooseRoyalById.get(cardId);
    if (m) dispatch(m);
  };

  const bagTotal = TOKEN_COLORS.reduce((s, c) => s + state.bag[c], 0);

  const showWildModal = isMyTurn && state.phase === 'assign_wild';
  const showDiscardModal = isMyTurn && state.phase === 'discard';
  const showRoyalModal = isMyTurn && state.phase === 'choose_royal';
  const showGameOver = state.phase === 'game_over';

  return (
    <div className={styles.gameRoot}>
      <div className={styles.topBar}>
        <div className={styles.brand}>
          <h1>Splendor Duel</h1>
          {!showGameOver && (
            <span className={`${styles.turnBanner} ${isMyTurn ? styles.turnMine : styles.turnTheirs}`}>
              {reconnecting ? 'Reconnecting…' : isMyTurn ? 'Your move' : `${oppName}'s move`}
            </span>
          )}
        </div>
        <div className={styles.headerMeta}>
          {info.sessionId && <>Session <strong>{info.sessionId}</strong></>}
          {onLeave && !showGameOver && <button onClick={onLeave}>Menu</button>}
        </div>
      </div>

      {showGameOver ? (
        <GameOver state={state} myPlayerId={myPlayerId} opponentName={oppName} onPlayAgain={reset} />
      ) : (
        <div className={styles.layout}>
          <div className={styles.players}>
            <div ref={opponentRef} className={styles.opponent}>
              <PlayerArea
                state={state}
                legal={legal}
                playerIndex={opponentId}
                isViewer={false}
                isActive={state.currentPlayer === opponentId}
                name={oppName}
                isMyTurn={isMyTurn}
                onBuyReserved={() => { /* opponent's reserved are hidden */ }}
                onTakeOpponentToken={onTakeOpponentToken}
              />
            </div>
            <div className={styles.viewer}>
              <PlayerArea
                state={state}
                legal={legal}
                playerIndex={myPlayerId}
                isViewer={true}
                isActive={state.currentPlayer === myPlayerId}
                name={myName}
                isMyTurn={isMyTurn}
                onBuyReserved={onBuyCard}
              />
            </div>
          </div>

          <div className={styles.stage}>
            <Pyramid
              state={state}
              legal={legal}
              isMyTurn={isMyTurn}
              onBuyCard={onBuyCard}
              onReservePyramidCard={onReservePyramidCard}
              onReserveDeckTop={onReserveDeckTop}
            />
          </div>

          <div className={styles.table}>
            <div ref={boardRef} className={`surface ${styles.boardPanel}`}>
              <Board
                board={state.board}
                selected={new Set(tokenSelection.selected)}
                clickable={cellInteraction.clickable}
                dimmed={cellInteraction.dimmed}
                onCellClick={cellInteraction.onClick}
              />
              <div className={styles.tableInfo}>
                <span>Bag <strong>{bagTotal}</strong></span>
                <span>Privileges on table <strong>{state.privileges}</strong></span>
              </div>
            </div>
            <div className={styles.controls}>
              <TurnControls
                state={state}
                legal={legal}
                isMyTurn={isMyTurn}
                waitingHint={reconnecting ? 'Connection lost. Getting you back into the game...' : waitingHint}
                canUndo={info.canUndo}
                selectionLength={tokenSelection.selected.length}
                canConfirmTake={tokenSelection.canConfirm}
                errorMessage={info.errorMessage}
                onConfirmTake={onConfirmTake}
                onCancelTake={tokenSelection.clear}
                onUndo={undo}
                onDispatch={dispatch}
                privilegeModeOn={privilegeModeOn}
                togglePrivilegeMode={() => setPrivilegeModeOn(v => !v)}
              />
            </div>
            <div className={styles.royals}>
              <RoyalCards state={state} />
            </div>
          </div>
        </div>
      )}

      {showWildModal && <WildAssignModal legal={legal} onAssign={onAssignWild} />}
      {showDiscardModal && (
        <DiscardModal state={state} legal={legal} playerId={myPlayerId} onDiscard={onDiscard} />
      )}
      {showRoyalModal && <RoyalChoiceModal state={state} onChoose={onChooseRoyal} />}
    </div>
  );
}

const EMPTY_LINES: readonly Extract<Action, { type: 'TAKE_TOKENS' }>[] = [];
