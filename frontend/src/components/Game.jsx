import { useEffect, useMemo, useState } from 'react';
import { fenStringToPositionObject } from 'react-chessboard';
import { Link } from 'react-router-dom';
import { useSession } from '../session.jsx';
import { NAMES, POCKET_ORDER } from '../pieces.js';
import { useAnalysis } from '../useAnalysis.js';
import Analysis, { EvaluationBar } from './Analysis.jsx';
import Board from './Board.jsx';
import Dialog from './Dialog.jsx';
import PlayerRow, { PieceIcon } from './PlayerRow.jsx';

const BUY_ORDER = ['r', 'q'];

const SELECTED = { backgroundColor: 'rgba(246, 230, 70, 0.75)' };
const TARGET = { backgroundImage: 'radial-gradient(circle, rgba(0, 0, 0, 0.3) 22%, transparent 24%)' };
const CAPTURE = { backgroundImage: 'radial-gradient(circle, transparent 58%, rgba(0, 0, 0, 0.3) 60%)' };
const PLACEABLE = { boxShadow: 'inset 0 0 0 4px #14a58a' };
const PAID = { backgroundImage: 'radial-gradient(circle, #14a58a 20%, transparent 22%)' };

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
  const [selected, setSelected] = useState(null); // { square } or { piece }
  const [pending, setPending] = useState(null); // Position shown until the server answers.
  const [promotion, setPromotion] = useState(null); // { from, to }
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
  useEffect(() => {
    setSelected(null);
    setPromotion(null);
  }, [state.fen, state.status]);

  const serverPosition = useMemo(() => fenStringToPositionObject(state.fen, 8, 8), [state.fen]);
  const position = pending ?? serverPosition;
  const playing = state.status === 'playing';
  const canAct = playing && connected && !pending && state.turn === state.color;

  const targetsFrom = (square) =>
    state.legal_moves.filter((uci) => uci.startsWith(square)).map((uci) => uci.slice(2, 4));

  function sendMove(from, to, promoteTo = '') {
    if (!send({ type: 'move', uci: from + to + promoteTo })) return;
    const next = { ...serverPosition, [to]: serverPosition[from] };
    if (promoteTo) next[to] = { pieceType: `${state.color}${promoteTo.toUpperCase()}` };
    delete next[from];
    setPending(next);
    setSelected(null);
  }

  function tryMove(from, to) {
    if (!canAct || !to) return false;
    const matching = state.legal_moves.filter((uci) => uci.startsWith(from + to));
    if (matching.length === 0) return false;
    if (matching.length > 1) {
      setPromotion({ from, to });
      return false;
    }
    sendMove(from, to);
    return true;
  }

  function clickSquare({ square }) {
    if (!canAct) return;
    if (selected?.piece) {
      const allowed = state.placeable.includes(square) || state.empty_squares.includes(square);
      if (allowed && send({ type: 'place', piece: selected.piece, square })) {
        setPending({
          ...serverPosition,
          [square]: { pieceType: `${state.color}${selected.piece.toUpperCase()}` },
        });
      }
      setSelected(null);
      return;
    }
    if (selected?.square && tryMove(selected.square, square)) return;
    setSelected(square !== selected?.square && targetsFrom(square).length > 0 ? { square } : null);
  }

  const squareStyles = {};
  if (canAct && selected?.square) {
    squareStyles[selected.square] = SELECTED;
    for (const square of targetsFrom(selected.square)) squareStyles[square] = position[square] ? CAPTURE : TARGET;
  }
  if (canAct && selected?.piece) {
    for (const square of state.placeable) squareStyles[square] = PLACEABLE;
    for (const square of state.empty_squares) squareStyles[square] = PAID;
  }

  const opponentColor = state.color === 'w' ? 'b' : 'w';
  const canRoll = canAct && state.points >= state.roll_price;
  const canPlace = canAct && state.placeable.length + state.empty_squares.length > 0;
  const steps = [state.roll_price, ...BUY_ORDER.map((piece) => state.buy_prices[piece])];

  let hint = 'Roll or buy a piece, save up, or make a move.';
  if (!canAct) hint = 'Your pieces wait here until you place them.';
  else if (selected?.piece) {
    const options = [];
    if (state.placeable.length > 0) options.push('a pawn to replace for free');
    if (state.empty_squares.length > 0) options.push(`a dotted square for ${state.empty_square_fee} points`);
    hint = `Place your ${NAMES[selected.piece]}: choose ${options.join(', or ')}.`;
  }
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
          styles={squareStyles}
          bar={analysis.on && (
            <EvaluationBar color={state.color} value={analysis.latest} result={playing ? null : state} />
          )}
          options={{
            allowDragging: true,
            canDragPiece: ({ square }) => canAct && targetsFrom(square).length > 0,
            onPieceDrag: ({ square }) => setSelected({ square }),
            onPieceDrop: ({ sourceSquare, targetSquare }) => tryMove(sourceSquare, targetSquare),
            onSquareClick: clickSquare,
          }}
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
            <button className="roll" disabled={!canRoll} onClick={() => send({ type: 'roll' })}>
              Roll a piece <span>{state.roll_price} points</span>
            </button>
            <div className="shop">
              {BUY_ORDER.map((piece) => (
                <button
                  key={piece}
                  disabled={!canAct || state.points < state.buy_prices[piece]}
                  onClick={() => send({ type: 'buy', piece })}
                >
                  Buy a {NAMES[piece]} <span>{state.buy_prices[piece]} points</span>
                </button>
              ))}
            </div>

            <div className="pocket">
              {POCKET_ORDER.map((piece) => {
                const count = state.pocket[piece];
                const isNew = gained?.piece === piece;
                return (
                  <button
                    key={isNew ? `${piece}-${gained.id}` : piece}
                    className={isNew ? 'new' : ''}
                    aria-label={`${NAMES[piece]}, ${count} available`}
                    aria-pressed={selected?.piece === piece}
                    disabled={!canPlace || count === 0}
                    onClick={() => setSelected(selected?.piece === piece ? null : { piece })}
                  >
                    <PieceIcon color={state.color} piece={piece} />
                    <span>{count}</span>
                  </button>
                );
              })}
            </div>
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

      {promotion && (
        <Dialog title="Promote to" onClose={() => setPromotion(null)}>
          <div className="pocket">
            {['q', 'r', 'b', 'n'].map((piece) => (
              <button
                key={piece}
                aria-label={NAMES[piece]}
                onClick={() => {
                  sendMove(promotion.from, promotion.to, piece);
                  setPromotion(null);
                }}
              >
                <PieceIcon color={state.color} piece={piece} />
              </button>
            ))}
          </div>
        </Dialog>
      )}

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
