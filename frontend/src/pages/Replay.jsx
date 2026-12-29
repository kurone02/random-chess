import { useEffect, useMemo, useRef, useState } from 'react';
import { fenStringToPositionObject } from 'react-chessboard';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api.js';
import Analysis, { EvaluationBar } from '../components/Analysis.jsx';
import Board from '../components/Board.jsx';
import PlayerRow from '../components/PlayerRow.jsx';
import { describe, resultText } from '../pieces.js';
import { useSession } from '../session.jsx';
import { useAnalysis } from '../useAnalysis.js';

const NO_MOVES_LEFT = ['checkmate', 'stalemate'];

function Viewer({ match }) {
  const { me } = useSession();
  const [index, setIndex] = useState(0);
  const [color, setColor] = useState(match.color);
  const current = useRef(null);
  const last = match.steps.length - 1;
  const positions = useMemo(() => match.steps.map((step) => fenStringToPositionObject(step.fen, 8, 8)), [match]);
  const go = (to) => setIndex((from) => Math.max(0, Math.min(last, typeof to === 'function' ? to(from) : to)));

  const step = match.steps[index];
  const turn = step.fen.split(' ')[1];
  const over = index === last && NO_MOVES_LEFT.includes(match.end_reason);
  const analysis = useAnalysis({ code: match.code, step: index, situation: String(index), wanted: Boolean(me) && !over });

  useEffect(() => {
    const steps = { ArrowLeft: (i) => i - 1, ArrowRight: (i) => i + 1, Home: 0, End: last };
    function onKey(event) {
      if (!(event.key in steps) || event.altKey || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      go(steps[event.key]);
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [last]);
  useEffect(() => {
    // Not scrollIntoView, which would move the page as well.
    const item = current.current;
    if (item) item.parentElement.scrollTop = item.offsetTop - item.parentElement.clientHeight / 2;
  }, [index]);

  const row = (side) => (
    <PlayerRow
      player={side === 'w' ? match.white : match.black}
      color={side}
      seconds={step.seconds?.[side]}
      points={step.points[side]}
      pocket={step.pockets[side]}
    />
  );
  return (
    <div className="game">
      <div className="board-column">
        {row(color === 'w' ? 'b' : 'w')}
        <Board
          fen={step.fen}
          position={positions[index]}
          color={color}
          lastMove={step.last_move}
          checked={step.check && turn}
          suggestion={analysis.suggestion}
          bar={analysis.on && <EvaluationBar color={color} value={analysis.latest} result={over ? match : null} />}
        />
        {row(color)}
        <div className="steps">
          <button aria-label="First position" disabled={index === 0} onClick={() => go(0)}>«</button>
          <button aria-label="Back" disabled={index === 0} onClick={() => go((i) => i - 1)}>‹</button>
          <button aria-label="Forward" disabled={index === last} onClick={() => go((i) => i + 1)}>›</button>
          <button aria-label="Last position" disabled={index === last} onClick={() => go(last)}>»</button>
          <button className="flip" onClick={() => setColor(color === 'w' ? 'b' : 'w')}>Flip</button>
        </div>
      </div>
      <aside className="panel">
        <p className="status">{resultText(match)}</p>
        <p className="muted">{new Date(match.played_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</p>
        {last === 0
          ? <p className="muted">The moves of this match were not kept, only how it ended. Newer matches can be replayed.</p>
          : (
            <ol className="moves" aria-label="Moves">
              {match.steps.map((other, number) => (
                <li key={number} ref={number === index ? current : null}>
                  <button aria-current={number === index ? 'step' : undefined} onClick={() => go(number)}>
                    {number === 0
                      ? 'Start'
                      : <><span className={`disc ${other.by}`} role="img" aria-label={other.by === 'w' ? 'White' : 'Black'} />{describe(other.action, positions[number - 1])}</>}
                  </button>
                </li>
              ))}
            </ol>
          )}
        {me
          ? <Analysis analysis={analysis} position={positions[index]} note="Shows who is better and the best moves." idle="The match is over here. Step back to analyze." />
          : <p className="muted"><Link to="/signin">Sign in</Link> to analyze this match.</p>}
      </aside>
    </div>
  );
}

export default function Replay() {
  const code = useParams().code.toUpperCase();
  const [match, setMatch] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let ignore = false;
    setMatch(null);
    setError(null);
    api(`/matches/${encodeURIComponent(code)}/replay`).then(
      (found) => ignore || setMatch(found),
      (failure) => ignore || setError(failure.message),
    );
    return () => {
      ignore = true;
    };
  }, [code]);

  if (!match) return <p className="notice" role="status">{error ?? 'Loading…'}</p>;
  return <Viewer key={match.code} match={match} />;
}
