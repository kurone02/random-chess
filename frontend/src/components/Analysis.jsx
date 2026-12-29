import { describe, NAMES, POCKET_ORDER } from '../pieces.js';

const pawns = (score) => (Math.abs(score) / 100).toFixed(1);

/** Everything the engine says is from White's side: positive is good for White. */
function scoreText({ score, mate, draws }) {
  if (draws) return 'Draw';
  const text = mate === null ? pawns(score) : `M${Math.abs(mate)}`;
  if (text === '0.0') return text;
  return `${(mate ?? score) < 0 ? '−' : '+'}${text}`;
}

/** White's share of the bar grows as White does better. White is on the side it plays from. */
export function EvaluationBar({ color, value, result }) {
  let share = 0.5;
  let text = '';
  if (result) {
    share = { w: 1, b: 0 }[result.winner] ?? 0.5;
    text = { w: '1–0', b: '0–1' }[result.winner] ?? '½';
  } else if (value) {
    share = value.chance;
    text = value.mate === null ? pawns(value.score) : `M${Math.abs(value.mate)}`;
  }
  const [whiteEdge, blackEdge] = color === 'w' ? ['bottom', 'top'] : ['top', 'bottom'];
  const label = text ? `Evaluation: ${text} for ${share < 0.5 ? 'Black' : 'White'}` : 'No evaluation yet';
  return (
    <div className="evaluation" role="img" aria-label={label}>
      <i style={{ [whiteEdge]: 0, height: `${100 * share}%` }} />
      <span style={share < 0.5 ? { [blackEdge]: 0, color: '#eeeeea' } : { [whiteEdge]: 0, color: '#171614' }}>{text}</span>
    </div>
  );
}

function MateNote({ mate }) {
  const count = Math.abs(mate);
  return <p className="advice"><strong>{mate > 0 ? 'White' : 'Black'} mates in {count} {count === 1 ? 'move' : 'moves'}.</strong></p>;
}

/** What to do with the turn after getting a piece. */
const plan = (action) => (action.buy ? `$${action.piece.toUpperCase()} ${action.notation}` : action.notation);

/** What to spend points on, and what to do with the turn after that. */
function Spending({ spend, score, onPlay }) {
  const rolls = spend.type === 'roll';
  return (
    <div className="advice">
      <p>
        <strong>{rolls ? 'Roll a piece first' : `Buy a ${NAMES[spend.piece]} first`} ({score}).</strong>{' '}
        {rolls ? 'Then, if you get a:' : <>Then: <b>{plan(spend.then)}</b></>}
      </p>
      {rolls ? (
        <ul>
          {POCKET_ORDER.map((piece) => (
            <li key={piece}><span>{NAMES[piece]}</span><b>{plan(spend.then[piece])}</b></li>
          ))}
        </ul>
      ) : onPlay && <button onClick={() => onPlay({ type: 'buy', piece: spend.piece })}>Buy it</button>}
      <p>Without that:</p>
    </div>
  );
}

/** `onPlay` is for places where a suggestion can be tried out. */
export default function Analysis({ analysis, position, note, idle, onPlay }) {
  const { on, toggle, answer, thinking, error } = analysis;
  const written = (option) => <><b>{option.notation}</b> <span className="muted">{describe(option, position)}</span></>;
  return (
    <div className="analysis">
      <button aria-pressed={on} onClick={toggle}>{on ? 'Turn analysis off' : 'Turn analysis on'}</button>
      {!on && note && <p className="muted">{note}</p>}
      {on && error && <p className="error" role="alert">{error}</p>}
      {thinking && !answer && <p className="muted">Thinking…</p>}
      {on && !answer && !thinking && !error && <p className="muted">{idle}</p>}
      {answer && (
        <>
          {answer.mate !== null && <MateNote mate={answer.mate} />}
          {answer.spend && <Spending spend={answer.spend} score={scoreText(answer)} onPlay={onPlay} />}
          <ol>
            {answer.best.map((option) => (
              <li key={option.uci ?? option.piece + option.square}>
                {onPlay
                  ? <button title="Play this" onClick={() => onPlay(option)}>{written(option)}</button>
                  : <span>{written(option)}</span>}
                <span>{scoreText(option)}</span>
              </li>
            ))}
          </ol>
          <p className="muted">
            In pawns: + is good for White, − for Black. M is moves to mate. Looked {answer.depth}{' '}
            {answer.depth === 1 ? 'turn' : 'turns'} ahead{thinking ? ' so far…' : '.'}
          </p>
        </>
      )}
    </div>
  );
}
