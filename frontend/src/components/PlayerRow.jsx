import { defaultPieces } from 'react-chessboard';
import { NAMES, POCKET_ORDER } from '../pieces.js';
import Clock from './Clock.jsx';

export function PieceIcon({ color, piece }) {
  return defaultPieces[`${color}${piece.toUpperCase()}`]();
}

/**
 * Name, points and pieces in hand if they may be seen, and clock. The clock only runs in
 * live matches, which say `since` when it had these `seconds`. In a replay it stands still.
 */
export default function PlayerRow({ player, color, active, seconds, since, points, pocket }) {
  return (
    <div className={`player${active ? ' active' : ''}`}>
      <span className={`disc ${color}`} aria-label={color === 'w' ? 'White' : 'Black'} role="img" />
      <strong>{player.username}</strong>
      {player.elo !== null && <span className="muted">{player.elo}</span>}
      {points !== undefined && (
        <span className="assets">
          <span>{points} {points === 1 ? 'point' : 'points'}</span>
          {POCKET_ORDER.filter((piece) => pocket[piece] > 0).map((piece) => (
            <span key={piece} role="img" aria-label={`${pocket[piece]} ${NAMES[piece]} in hand`}>
              <PieceIcon color={color} piece={piece} />
              {pocket[piece] > 1 && `×${pocket[piece]}`}
            </span>
          ))}
        </span>
      )}
      {seconds !== undefined && seconds !== null && (
        <Clock seconds={seconds} since={since} running={active && since !== undefined} label={`Time left for ${player.username}`} />
      )}
    </div>
  );
}
