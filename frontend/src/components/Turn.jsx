import { useEffect, useState } from 'react';
import { NAMES, POCKET_ORDER } from '../pieces.js';
import Dialog from './Dialog.jsx';
import { PieceIcon } from './PlayerRow.jsx';

export const BUY_ORDER = ['r', 'q'];

const SELECTED = { backgroundColor: 'rgba(246, 230, 70, 0.75)' };
const TARGET = { backgroundImage: 'radial-gradient(circle, rgba(0, 0, 0, 0.3) 22%, transparent 24%)' };
const CAPTURE = { backgroundImage: 'radial-gradient(circle, transparent 58%, rgba(0, 0, 0, 0.3) 60%)' };
const PLACEABLE = { boxShadow: 'inset 0 0 0 4px #14a58a' };
const PAID = { backgroundImage: 'radial-gradient(circle, #14a58a 20%, transparent 22%)' };

/**
 * Choosing what to do with a turn, in a match or while trying things out.
 *
 * `choices` is what the server says is possible, `color` whose turn it is, and `act` is
 * called with the action. `situation` changes whenever a selection stops making sense.
 */
export function useTurn({ choices, color, position, canAct, situation, act }) {
  const [selected, setSelected] = useState(null); // { square } or { piece }
  const [promotion, setPromotion] = useState(null); // { from, to }
  useEffect(() => {
    setSelected(null);
    setPromotion(null);
  }, [situation]);

  const targetsFrom = (square) =>
    choices.legal_moves.filter((uci) => uci.startsWith(square)).map((uci) => uci.slice(2, 4));

  function move(from, to, promoteTo = '') {
    if (act({ type: 'move', uci: from + to + promoteTo })) setSelected(null);
  }

  function tryMove(from, to) {
    if (!canAct || !to) return false;
    const matching = choices.legal_moves.filter((uci) => uci.startsWith(from + to));
    if (matching.length === 0) return false;
    if (matching.length > 1) {
      setPromotion({ from, to });
      return false;
    }
    move(from, to);
    return true;
  }

  function clickSquare({ square }) {
    if (!canAct) return;
    if (selected?.piece) {
      const allowed = choices.placeable.includes(square) || choices.empty_squares.includes(square);
      if (allowed) act({ type: 'place', piece: selected.piece, square });
      setSelected(null);
      return;
    }
    if (selected?.square && tryMove(selected.square, square)) return;
    setSelected(square !== selected?.square && targetsFrom(square).length > 0 ? { square } : null);
  }

  const styles = {};
  if (canAct && selected?.square) {
    styles[selected.square] = SELECTED;
    for (const square of targetsFrom(selected.square)) styles[square] = position[square] ? CAPTURE : TARGET;
  }
  if (canAct && selected?.piece) {
    for (const square of choices.placeable) styles[square] = PLACEABLE;
    for (const square of choices.empty_squares) styles[square] = PAID;
  }

  return {
    choices,
    color,
    canAct,
    canPlace: canAct && choices.placeable.length + choices.empty_squares.length > 0,
    selected: canAct ? selected : null,
    select: setSelected,
    styles,
    options: {
      allowDragging: true,
      canDragPiece: ({ square }) => canAct && targetsFrom(square).length > 0,
      onPieceDrag: ({ square }) => setSelected({ square }),
      onPieceDrop: ({ sourceSquare, targetSquare }) => tryMove(sourceSquare, targetSquare),
      onSquareClick: clickSquare,
    },
    promotion: promotion && {
      close: () => setPromotion(null),
      choose: (piece) => {
        move(promotion.from, promotion.to, piece);
        setPromotion(null);
      },
    },
  };
}

/** What to do after picking a piece from the pocket, or null. */
export function placingHint({ selected, choices }) {
  if (!selected?.piece) return null;
  const options = [];
  if (choices.placeable.length > 0) options.push('a pawn to replace for free');
  if (choices.empty_squares.length > 0) options.push(`a dotted square for ${choices.empty_square_fee} points`);
  return `Place your ${NAMES[selected.piece]}: choose ${options.join(', or ')}.`;
}

/** Rolling and buying. */
export function Shop({ turn, points, onRoll, onBuy }) {
  const { choices, canAct } = turn;
  return (
    <>
      <button className="roll" disabled={!canAct || points < choices.roll_price} onClick={onRoll}>
        Roll a piece <span>{choices.roll_price} points</span>
      </button>
      <div className="shop">
        {BUY_ORDER.map((piece) => (
          <button key={piece} disabled={!canAct || points < choices.buy_prices[piece]} onClick={() => onBuy(piece)}>
            Buy a {NAMES[piece]} <span>{choices.buy_prices[piece]} points</span>
          </button>
        ))}
      </div>
    </>
  );
}

/** The pieces in hand. `gained` is the one that just arrived. */
export function Pocket({ turn, pocket, gained }) {
  const { selected, select, canPlace, color } = turn;
  return (
    <div className="pocket">
      {POCKET_ORDER.map((piece) => {
        const count = pocket[piece];
        const isNew = gained?.piece === piece;
        return (
          <button
            key={isNew ? `${piece}-${gained.id}` : piece}
            className={isNew ? 'new' : ''}
            aria-label={`${NAMES[piece]}, ${count} available`}
            aria-pressed={selected?.piece === piece}
            disabled={!canPlace || count === 0}
            onClick={() => select(selected?.piece === piece ? null : { piece })}
          >
            <PieceIcon color={color} piece={piece} />
            <span>{count}</span>
          </button>
        );
      })}
    </div>
  );
}

export function PieceDialog({ title, color, pieces, onChoose, onClose, children }) {
  return (
    <Dialog title={title} onClose={onClose}>
      {children}
      <div className="pocket">
        {pieces.map((piece) => (
          <button key={piece} aria-label={NAMES[piece]} onClick={() => onChoose(piece)}>
            <PieceIcon color={color} piece={piece} />
          </button>
        ))}
      </div>
    </Dialog>
  );
}

export function PromotionDialog({ turn }) {
  if (!turn.promotion) return null;
  return (
    <PieceDialog
      title="Promote to"
      color={turn.color}
      pieces={['q', 'r', 'b', 'n']}
      onChoose={turn.promotion.choose}
      onClose={turn.promotion.close}
    />
  );
}
