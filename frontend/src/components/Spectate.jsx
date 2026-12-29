import { useMemo, useState } from 'react';
import { fenStringToPositionObject } from 'react-chessboard';
import { Link } from 'react-router-dom';
import { resultText } from '../pieces.js';
import { useAnalysis } from '../useAnalysis.js';
import Analysis, { EvaluationBar } from './Analysis.jsx';
import Board from './Board.jsx';
import PlayerRow from './PlayerRow.jsx';

/** A live match as others see it. Only analysts are sent `both`: the points and pieces in hand. */
export default function Spectate({ state, connected, error }) {
  const [color, setColor] = useState('w');
  const position = useMemo(() => fenStringToPositionObject(state.fen, 8, 8), [state.fen]);
  const playing = state.status === 'playing';
  const analyst = Boolean(state.both);
  const analysis = useAnalysis({
    code: state.code,
    situation: JSON.stringify([state.fen, state.both]),
    wanted: analyst && connected && playing,
  });

  const row = (side) => (
    <PlayerRow
      player={side === 'w' ? state.white : state.black}
      color={side}
      active={playing && state.turn === side}
      seconds={state.seconds_left?.[side]}
      since={state.received}
      points={state.both?.points[side]}
      pocket={state.both?.pockets[side]}
    />
  );
  const turn = state.turn === 'w' ? 'White' : 'Black';
  return (
    <div className="game">
      <div className="board-column">
        {row(color === 'w' ? 'b' : 'w')}
        <Board
          fen={state.fen}
          position={position}
          color={color}
          lastMove={state.last_move}
          checked={state.check && state.turn}
          suggestion={analysis.suggestion}
          bar={analysis.on && <EvaluationBar color={color} value={analysis.latest} result={playing ? null : state} />}
        />
        {row(color)}
      </div>
      <aside className="panel">
        <p className="muted">You are watching{state.rated ? ' a rated match' : ''}.</p>
        <p className="status" role="status">
          {playing ? (state.check ? `${turn} is in check` : `${turn} to play`) : resultText(state)}
        </p>
        {!connected && !error && <p className="error" role="alert">Connection lost. Reconnecting…</p>}
        {error && <p className="error" role="alert">{error.text}</p>}
        {analyst && playing && <Analysis analysis={analysis} position={position} note="Only analysts see this. Keep it from the players." />}
        {playing && !analyst && <p className="muted">Points and pieces in hand stay secret until the match is over.</p>}
        {!playing && <Link className="button primary" to={`/replay/${state.code}`}>Replay and analyze</Link>}
        <button onClick={() => setColor(color === 'w' ? 'b' : 'w')}>Flip the board</button>
        <Link to="/watch">All live matches</Link>
      </aside>
    </div>
  );
}
