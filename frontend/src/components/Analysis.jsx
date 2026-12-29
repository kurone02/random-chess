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
  let forWhite = 0; // In 1/100 pawn.
  let text = '';
  if (result) {
    forWhite = { w: Infinity, b: -Infinity }[result.winner] ?? 0;
    text = { w: '1–0', b: '0–1' }[result.winner] ?? '½';
  } else if (value) {
    forWhite = value.mate === null ? value.score : value.mate * Infinity;
    text = value.mate === null ? pawns(value.score) : `M${Math.abs(value.mate)}`;
  }
  const share = 50 + 50 * Math.tanh(forWhite / 800);
  const [whiteEdge, blackEdge] = color === 'w' ? ['bottom', 'top'] : ['top', 'bottom'];
  const label = text ? `Evaluation: ${text} for ${forWhite < 0 ? 'Black' : 'White'}` : 'No evaluation yet';
  return (
    <div className="evaluation" role="img" aria-label={label}>
      <i style={{ [whiteEdge]: 0, height: `${share}%` }} />
      <span style={forWhite < 0 ? { [blackEdge]: 0, color: '#eeeeea' } : { [whiteEdge]: 0, color: '#171614' }}>{text}</span>
    </div>
  );
}

function MateNote({ mate }) {
  const count = Math.abs(mate);
  return <p className="advice"><strong>{mate > 0 ? 'White' : 'Black'} mates in {count} {count === 1 ? 'move' : 'moves'}.</strong></p>;
}

/** What to do with the turn after getting a piece. */
function plan(action, got, position) {
  if (action.type === 'move') return describe(action, position);
  const fee = action.fee ? ` (${action.fee} points)` : '';
  if (action.buy) return `Also buy a ${NAMES[action.piece]}, place it on ${action.square}${fee}`;
  return `Place ${action.piece === got ? 'it' : `the ${NAMES[action.piece]}`} on ${action.square}${fee}`;
}

/** What to spend points on, and what to do with the turn after that. */
function Spending({ spend, score, position }) {
  const rolls = spend.type === 'roll';
  return (
    <div className="advice">
      <p>
        <strong>{rolls ? 'Roll a piece first' : `Buy a ${NAMES[spend.piece]} first`} ({score}).</strong>{' '}
        {rolls ? 'Then, if you get a:' : `Then: ${plan(spend.then, spend.piece, position)}.`}
      </p>
      {rolls && (
        <ul>
          {POCKET_ORDER.map((piece) => (
            <li key={piece}><span>{NAMES[piece]}</span><span>{plan(spend.then[piece], piece, position)}</span></li>
          ))}
        </ul>
      )}
      <p>Without that:</p>
    </div>
  );
}

export default function Analysis({ analysis, position, note, idle }) {
  const { on, toggle, answer, thinking, error } = analysis;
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
          {answer.spend && <Spending spend={answer.spend} score={scoreText(answer)} position={position} />}
          <ol>
            {answer.best.map((option) => (
              <li key={option.uci ?? option.piece + option.square}>
                <span>{describe(option, position)}</span>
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
