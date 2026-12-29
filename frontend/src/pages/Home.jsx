import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../api.js';
import { Tally } from '../results.jsx';
import { useSession } from '../session.jsx';

const MINUTES = [3, 5, 10, 30];
const OPPONENTS = [
  { bot: null, name: 'Friend' },
  { bot: 'easy', name: 'Easy bot' },
  { bot: 'medium', name: 'Medium bot' },
  { bot: 'hard', name: 'Hard bot' },
  { bot: 'impossible', name: 'Impossible bot' },
];

function Choice({ legend, name, options, value, onChange }) {
  return (
    <fieldset>
      <legend>{legend}</legend>
      {options.map((option) => (
        <label key={option.name}>
          <input
            type="radio"
            name={name}
            checked={value === option.value}
            onChange={() => onChange(option.value)}
          />
          {option.name}
        </label>
      ))}
    </fieldset>
  );
}

function Lobby() {
  const { me, refresh } = useSession();
  const navigate = useNavigate();
  const [code, setCode] = useState('');
  const [minutes, setMinutes] = useState(10);
  const [bot, setBot] = useState(null);
  const [color, setColor] = useState('w');
  const [error, setError] = useState(null);

  useEffect(() => {
    refresh(); // The rating and active match may have changed since the last page.
  }, [refresh]);

  async function open(request) {
    setError(null);
    try {
      const match = await request;
      navigate(`/match/${match.code}`);
    } catch (failure) {
      setError(failure.message);
    }
  }

  if (me.active_match) {
    return (
      <div className="lobby">
        <p>You have a match in progress.</p>
        <Link className="button primary" to={`/match/${me.active_match}`}>Return to match {me.active_match}</Link>
      </div>
    );
  }

  return (
    <div className="lobby">
      <form
        className="create"
        onSubmit={(event) => {
          event.preventDefault();
          open(api('/matches', { method: 'POST', body: { minutes, bot, color: bot ? color : 'w' } }));
        }}
      >
        <Choice
          legend="Opponent"
          name="opponent"
          options={OPPONENTS.map((option) => ({ name: option.name, value: option.bot }))}
          value={bot}
          onChange={setBot}
        />
        {bot && (
          <Choice
            legend="You play"
            name="color"
            options={[{ name: 'White', value: 'w' }, { name: 'Black', value: 'b' }]}
            value={color}
            onChange={setColor}
          />
        )}
        <Choice
          legend="Minutes per player"
          name="minutes"
          options={MINUTES.map((option) => ({ name: option, value: option }))}
          value={minutes}
          onChange={setMinutes}
        />
        <button className="primary">{bot ? 'Play' : 'Create a match'}</button>
        <small>{bot ? 'Bot matches do not change your rating.' : 'You play White, and get a code to share.'}</small>
      </form>
      <form
        className="join"
        onSubmit={(event) => {
          event.preventDefault();
          open(api(`/matches/${encodeURIComponent(code.trim())}/join`, { method: 'POST' }));
        }}
      >
        <label htmlFor="code">or join a friend with a code</label>
        <div>
          <input
            id="code"
            value={code}
            onChange={(event) => setCode(event.target.value.toUpperCase())}
            maxLength={6}
            required
            autoComplete="off"
            spellCheck={false}
          />
          <button>Join</button>
        </div>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
      <p className="muted">
        <Link to={`/player/${me.username}`}>Rating {me.elo}</Link> · <Tally {...me} />
      </p>
    </div>
  );
}

export default function Home() {
  const { me } = useSession();
  return (
    <div className="home">
      <section>
        <h1>Start with a queen and pawns. Roll for the rest.</h1>
        {me ? (
          <Lobby />
        ) : (
          <div className="lobby">
            <Link className="button primary" to="/signup">Create an account</Link>
            <Link className="button" to="/signin">Sign in</Link>
          </div>
        )}
      </section>
      <section className="rules">
        <h2>How it works</h2>
        <dl>
          <dt>Your army</dt>
          <dd>Each side has a king, a queen and fourteen pawns.</dd>
          <dt>Points</dt>
          <dd>You gain 1 point every turn, plus the value of what you capture: pawn 1, knight or bishop 3, rook 5, queen 9.</dd>
          <dt>Rolling</dt>
          <dd>On your turn, spend 7 points for a random piece: usually a knight or bishop, sometimes a rook, and 1 time in 100 a queen. Rolling does not end your turn.</dd>
          <dt>Buying</dt>
          <dd>Or save up and choose: a rook for 10 points, or a queen for 20. Buying does not end your turn either.</dd>
          <dt>Placing</dt>
          <dd>Swap a piece you rolled or bought for one of your pawns. Or pay 5 points to put it on an empty square in your half and keep the pawn. Placing takes your turn, and you cannot do it while in check.</dd>
          <dt>Winning</dt>
          <dd>Checkmate, or your opponent running out of time. All other chess rules apply.</dd>
          <dt>Marking the board</dt>
          <dd>Right-click a square to color it red, or drag with the right button to draw an arrow. Only you see them, and a left click clears them.</dd>
        </dl>
      </section>
    </div>
  );
}
