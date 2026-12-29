import { useEffect, useMemo, useState } from 'react';
import { fenStringToPositionObject } from 'react-chessboard';
import { Link } from 'react-router-dom';
import { useSession } from '../session.jsx';
import { POCKET_ORDER } from '../pieces.js';
import { useAnalysis } from '../useAnalysis.js';
import Analysis, { EvaluationBar } from './Analysis.jsx';
import Board from './Board.jsx';
import Dialog from './Dialog.jsx';
import PlayerRow from './PlayerRow.jsx';
import { BUY_ORDER, placingHint, Pocket, PromotionDialog, Shop, useTurn } from './Turn.jsx';

function statusText(state) {
  if (state.status === 'finished') {
    if (!state.winner) return `Draw by ${state.end_reason}`;
    if (state.end_reason === 'timeout') return state.winner === state.color ? 'You win on time' : 'You lose on time';
    return `${state.winner === state.color ? 'You win' : 'You lose'} by ${state.end_reason}`;
  }
  const mine = state.turn === state.color;
  if (state.check) return mine ? 'You are in check' : 'Your opponent is in check';
  return mine ? 'Your turn' : "Opponent's turn";
}

export default function Game({ state, connected, error, gained, send }) {
  const [pending, setPending] = useState(null); // Position shown until the server answers.
  const [resigning, setResigning] = useState(false);

  const { me } = useSession();
  const mayAnalyze = me?.is_analyst && !state.rated;
  const analysis = useAnalysis({
    code: state.code,
    // Rolling and buying change what is best without changing the position.
    situation: JSON.stringify([state.fen, state.points, state.pocket]),
    wanted: connected && state.status === 'playing' && state.turn === state.color,
  });

  // Every answer from the server replaces whatever was assumed locally.
  useEffect(() => {
    setPending(null);
  }, [state, error, connected]);

  const serverPosition = useMemo(() => fenStringToPositionObject(state.fen, 8, 8), [state.fen]);
  const position = pending ?? serverPosition;
  const playing = state.status === 'playing';
  const canAct = playing && connected && !pending && state.turn === state.color;

  function act(action) {
    if (!send(action)) return false;
    const next = { ...serverPosition };
    if (action.type === 'move') {
      const [from, to, promoteTo] = [action.uci.slice(0, 2), action.uci.slice(2, 4), action.uci.slice(4)];
      next[to] = promoteTo ? { pieceType: `${state.color}${promoteTo.toUpperCase()}` } : serverPosition[from];
      delete next[from];
    } else {
      next[action.square] = { pieceType: `${state.color}${action.piece.toUpperCase()}` };
    }
    setPending(next);
    return true;
  }
  const situation = `${state.fen} ${state.status}`;
  const turn = useTurn({ choices: state, color: state.color, position, canAct, situation, act });

  const opponentColor = state.color === 'w' ? 'b' : 'w';
  const canRoll = canAct && state.points >= state.roll_price;
  const steps = [state.roll_price, ...BUY_ORDER.map((piece) => state.buy_prices[piece])];

  let hint = 'Roll or buy a piece, save up, or make a move.';
  if (!canAct) hint = 'Your pieces wait here until you place them.';
  else if (turn.selected?.piece) hint = placingHint(turn);
  else if (state.check) hint = 'You cannot place a piece while in check.';
  else if (POCKET_ORDER.some((piece) => state.pocket[piece])) hint = 'Pick a piece, then where to place it. That ends your turn.';
  else if (!canRoll) hint = 'Every turn earns 1 point. Captures earn more.';

  const row = (color) => (
    <PlayerRow
      player={color === 'w' ? state.white : state.black}
      color={color}
      active={playing && state.turn === color}
      seconds={state.seconds_left?.[color]}
      since={state.received}
    />
  );

  return (
    <div className="game">
      <div className="board-column">
        {row(opponentColor)}
        <Board
          fen={state.fen}
          position={position}
          color={state.color}
          lastMove={state.last_move}
          checked={state.check && !pending && state.turn}
          suggestion={canAct ? analysis.suggestion : null}
          styles={turn.styles}
          bar={analysis.on && (
            <EvaluationBar color={state.color} value={analysis.latest} result={playing ? null : state} />
          )}
          options={turn.options}
        />
        {row(state.color)}
      </div>

      <aside className="panel">
        <p className="status" role="status">{statusText(state)}</p>
        {!connected && <p className="error" role="alert">Connection lost. Reconnecting…</p>}
        {error && <p className="error" role="alert">{error.text}</p>}

        {playing ? (
          <>
            <div className="points">
              <span className="total">{state.points}</span>
              <span>{state.points === 1 ? 'point' : 'points'}</span>
              <div className="pips" aria-hidden="true">
                {Array.from({ length: Math.max(...steps) }, (_, index) => (
                  <i
                    key={index}
                    className={`${index < state.points ? 'full' : ''}${steps.includes(index + 1) ? ' step' : ''}`}
                  />
                ))}
              </div>
            </div>
            <Shop
              turn={turn}
              points={state.points}
              onRoll={() => send({ type: 'roll' })}
              onBuy={(piece) => send({ type: 'buy', piece })}
            />
            <Pocket turn={turn} pocket={state.pocket} gained={gained} />
            <p className="muted hint">{hint}</p>
            {mayAnalyze && (
              <Analysis
                analysis={analysis}
                position={serverPosition}
                note="Analysts only. This match will not count for the bot leaderboard, and only you will see it."
                idle="Waiting for your turn…"
              />
            )}
            <button className="quiet" onClick={() => setResigning(true)}>Resign</button>
          </>
        ) : (
          <>
            <Link className="button primary" to="/">Back to the lobby</Link>
            <Link className="button" to={`/replay/${state.code}`}>Replay and analyze</Link>
          </>
        )}
      </aside>

      <PromotionDialog turn={turn} />

      {resigning && playing && (
        <Dialog title="Resign this match?" onClose={() => setResigning(false)}>
          <p>Your opponent wins{state.rated && ' and your rating goes down'}.</p>
          <div className="row">
            <button
              className="danger"
              onClick={() => {
                send({ type: 'resign' });
                setResigning(false);
              }}
            >
              Resign
            </button>
            <button onClick={() => setResigning(false)}>Keep playing</button>
          </div>
        </Dialog>
      )}
    </div>
  );
}
