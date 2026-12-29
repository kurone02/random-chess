import { Chessboard } from 'react-chessboard';
import { RatingIcon } from '../ratings.jsx';
import { useMarks } from '../useMarks.js';

const LAST_MOVE = { backgroundColor: 'rgba(246, 230, 70, 0.5)' };
const MARKED = { backgroundColor: 'rgba(235, 80, 65, 0.8)' };
const CHECK = { backgroundImage: 'radial-gradient(circle, #ff1a1a 25%, rgba(225, 0, 0, 0.75) 50%, rgba(170, 0, 0, 0) 90%)' };
const SUGGESTED = { boxShadow: 'inset 0 0 0 5px #3d8bfd' };
const SUGGESTED_ARROW = '#3d8bfd';

/** The top right corner of a square. */
function corner(square, color) {
  const [file, rank] = [square.charCodeAt(0) - 97, Number(square[1]) - 1];
  const [right, top] = color === 'w' ? [7 - file, 7 - rank] : [file, rank];
  return { right: `${right * 12.5}%`, top: `${top * 12.5}%` };
}

/**
 * The board as everyone sees it: players, spectators and in replays.
 *
 * `checked` is the color whose king is in check, `suggestion` an action to point out, and
 * `styles` and `options` are for whoever can move the pieces. `badge` shows how good the
 * action was that led here: { square, rating }.
 */
export default function Board({ fen, position, color, lastMove, checked, suggestion, styles = {}, options, bar, badge }) {
  const marks = useMarks(fen);

  const squareStyles = {};
  const add = (square, style) => {
    squareStyles[square] = { ...squareStyles[square], ...style };
  };
  for (const square of lastMove) add(square, LAST_MOVE);
  for (const square of marks.squares) add(square, MARKED);
  if (checked) add(Object.keys(position).find((square) => position[square].pieceType === `${checked}K`), CHECK);
  for (const [square, style] of Object.entries(styles)) add(square, style);

  let { arrows } = marks;
  if (suggestion?.type === 'place') add(suggestion.square, SUGGESTED);
  if (suggestion?.type === 'move') {
    const [startSquare, endSquare] = [suggestion.uci.slice(0, 2), suggestion.uci.slice(2, 4)];
    arrows = [
      ...arrows.filter((arrow) => arrow.startSquare !== startSquare || arrow.endSquare !== endSquare),
      { startSquare, endSquare, color: SUGGESTED_ARROW },
    ];
  }

  return (
    <div className="board-row">
      {bar}
      <div className="board">
        <Chessboard
          options={{
            id: 'match',
            position,
            boardOrientation: color === 'w' ? 'white' : 'black',
            squareStyles,
            lightSquareStyle: { backgroundColor: '#eaebcf' },
            darkSquareStyle: { backgroundColor: '#729453' },
            lightSquareNotationStyle: { color: '#5a783f' },
            darkSquareNotationStyle: { color: '#f6f7e6' },
            allowDrawingArrows: false, // useMarks does that.
            allowDragging: false,
            arrows,
            ...marks.handlers,
            ...options,
          }}
        />
        {badge && <div className="badge" style={corner(badge.square, color)}><RatingIcon rating={badge.rating} /></div>}
      </div>
    </div>
  );
}
