export const NAMES = { n: 'knight', b: 'bishop', r: 'rook', q: 'queen' };
export const POCKET_ORDER = ['n', 'b', 'r', 'q'];

const ALL_NAMES = { p: 'pawn', k: 'king', ...NAMES };
const capital = (word) => word[0].toUpperCase() + word.slice(1);

/** An action in words, given the position before it. */
export function describe(action, position) {
  if (action.type === 'roll') return `Rolled a ${NAMES[action.piece]}`;
  if (action.type === 'buy') return `Bought a ${NAMES[action.piece]}`;
  if (action.type === 'place') return `${capital(NAMES[action.piece])} placed on ${action.square}${action.fee ? ` (${action.fee} points)` : ''}`;
  const [from, to] = [action.uci.slice(0, 2), action.uci.slice(2, 4)];
  const piece = ALL_NAMES[position[from]?.pieceType[1].toLowerCase()] ?? 'piece';
  const promotion = action.uci[4] ? `, becomes a ${NAMES[action.uci[4]]}` : '';
  return `${capital(piece)} ${from} ${position[to] ? '×' : '→'} ${to}${promotion}`;
}

/** How a match ended, for someone who did not play it. */
export function resultText({ winner, end_reason: reason }) {
  if (!winner) return `Draw by ${reason}`;
  return `${winner === 'w' ? 'White' : 'Black'} won ${reason === 'timeout' ? 'on time' : `by ${reason}`}`;
}
