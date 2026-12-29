import { useEffect, useMemo, useState } from 'react';
import { fenStringToPositionObject } from 'react-chessboard';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api.js';
import Analysis, { EvaluationBar } from '../components/Analysis.jsx';
import Board from '../components/Board.jsx';
import Moves from '../components/Moves.jsx';
import PlayerRow from '../components/PlayerRow.jsx';
import Review, { useReview } from '../components/Review.jsx';
import { PieceDialog, placingHint, Pocket, PromotionDialog, Shop, useTurn } from '../components/Turn.jsx';
import { POCKET_ORDER, resultText } from '../pieces.js';
import { RatingNote } from '../ratings.jsx';
import { useSession } from '../session.jsx';
import { useAnalysis } from '../useAnalysis.js';
import { useBranches } from '../useBranches.js';

const NO_MOVES_LEFT = ['checkmate', 'stalemate'];
const NOTHING = { legal_moves: [], placeable: [], empty_squares: [] };

function Viewer({ match }) {
  const { me } = useSession();
  const { code, steps } = match;
  const last = steps.length - 1;
  const [color, setColor] = useState(match.color);
  const [rolling, setRolling] = useState(false); // While choosing what a roll brings.
  const tree = useBranches({ code, steps, mayPlay: Boolean(me) });
  const review = useReview({ code, count: last, step: tree.branch ? null : tree.step, wanted: Boolean(me) });
  const { here, branch, step, view } = tree;

  const position = useMemo(() => fenStringToPositionObject(view.fen, 8, 8), [view.fen]);
  const side = view.fen.split(' ')[1];
  const atEnd = !branch && step === last;
  const over = branch ? Boolean(view.end_reason) : atEnd && NO_MOVES_LEFT.includes(match.end_reason);
  const analysis = useAnalysis({ code, step, line: tree.line, situation: here, wanted: Boolean(me) && !over });
  const judged = branch ? branch.judged : review.ratings[step];

  const canAct = Boolean(me && tree.choices) && !over && !tree.busy;
  const turn = useTurn({ choices: tree.choices ?? NOTHING, color: side, position, canAct, situation: here, act: tree.act });

  useEffect(() => {
    const targets = { ArrowLeft: tree.previous, ArrowRight: tree.next, Home: '0', End: String(last) };
    function onKey(event) {
      if (!(event.key in targets) || event.altKey || event.ctrlKey || event.metaKey || document.querySelector('dialog[open]')) return;
      event.preventDefault();
      if (targets[event.key] !== undefined) tree.go(targets[event.key]);
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const row = (of) => (
    <PlayerRow
      player={of === 'w' ? match.white : match.black}
      color={of}
      active={side === of && !over}
      seconds={branch ? null : view.seconds?.[of]}
      points={view.points[of]}
      pocket={view.pockets[of]}
    />
  );
  return (
    <div className="game reviewing">
      <div className="board-column">
        {row(color === 'w' ? 'b' : 'w')}
        <Board
          fen={here}
          position={position}
          color={color}
          lastMove={view.last_move}
          checked={view.check && side}
          suggestion={analysis.suggestion}
          bar={analysis.on && <EvaluationBar color={color} value={analysis.latest} result={over ? (branch ? view : match) : null} />}
          badge={judged?.rating && view.action?.type !== 'roll' && view.action?.type !== 'buy' ? { square: view.last_move.at(-1), rating: judged.rating } : null}
          styles={turn.styles}
          options={turn.options}
        />
        {row(color)}
        <div className="steps">
          <button aria-label="First position" disabled={here === '0'} onClick={() => tree.go('0')}>«</button>
          <button aria-label="Back" disabled={tree.previous === undefined} onClick={() => tree.go(tree.previous)}>‹</button>
          <button aria-label="Forward" disabled={tree.next === undefined} onClick={() => tree.go(tree.next)}>›</button>
          <button aria-label="Last position" disabled={atEnd} onClick={() => tree.go(String(last))}>»</button>
          <button className="flip" onClick={() => setColor(color === 'w' ? 'b' : 'w')}>Flip</button>
        </div>
      </div>
      <aside className="panel">
        <div>
          <p className="status">{resultText(match)}</p>
          <p className="muted">{new Date(match.played_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</p>
        </div>
        {last === 0
          ? <p className="muted">The moves of this match were not kept, only how it ended. Newer matches can be replayed.</p>
          : (
            <>
              <Review review={review} steps={steps} />
              <Moves steps={steps} ratings={review.ratings} tree={tree} />
              <p className="muted legend">🎲N rolled a knight · $R bought a rook · N@e4 placed a knight on e4</p>
              <RatingNote judged={judged} notation={view.action?.notation} working={branch ? !branch.unrated : review.working} />
            </>
          )}
        {me
          ? (
            <>
              <Analysis
                analysis={analysis}
                position={position}
                note="Shows who is better and the best moves."
                idle="The match is over here. Step back to analyze."
                onPlay={canAct ? tree.act : undefined}
              />
              {!over && (
                <section className="try" aria-label="Try your own moves">
                  <p>
                    <strong>Try your own moves</strong>{' '}
                    <span className="muted">
                      {placingHint(turn) ?? `for both sides. ${side === 'w' ? 'White' : 'Black'} is to play, with ${view.points[side]} points.`}
                    </span>
                  </p>
                  {tree.choices && (
                    <>
                      <Shop turn={turn} points={view.points[side]} onRoll={() => setRolling(true)} onBuy={(piece) => tree.act({ type: 'buy', piece })} />
                      {POCKET_ORDER.some((piece) => view.pockets[side][piece]) && <Pocket turn={turn} pocket={view.pockets[side]} />}
                    </>
                  )}
                </section>
              )}
              {branch && view.end_reason && <p className="muted">This branch ends here: {resultText(view)}.</p>}
              {branch && <button onClick={() => tree.go(String(step))}>Back to the match</button>}
              {tree.failure && <p className="error" role="alert">{tree.failure}</p>}
            </>
          )
          : <p className="muted"><Link to="/signin">Sign in</Link> to rate the moves, analyze and try your own.</p>}
      </aside>
      <PromotionDialog turn={turn} />
      {rolling && (
        <PieceDialog
          title="What does the roll bring?"
          color={side}
          pieces={POCKET_ORDER}
          onClose={() => setRolling(false)}
          onChoose={(piece) => {
            setRolling(false);
            tree.act({ type: 'roll', piece });
          }}
        />
      )}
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
