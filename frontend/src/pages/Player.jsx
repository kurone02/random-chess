import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api.js';
import { botName, percent, Result, Tally } from '../results.jsx';
import { useSession } from '../session.jsx';

const signed = (change) => (change > 0 ? `+${change}` : change < 0 ? `−${-change}` : '0');

function Profile({ username }) {
  const { me } = useSession();
  const [player, setPlayer] = useState(null);
  const [history, setHistory] = useState(null);
  const [error, setError] = useState(null);
  const path = `/players/${encodeURIComponent(username)}`;

  useEffect(() => {
    let ignore = false;
    Promise.all([api(path), api(`${path}/matches`)]).then(
      ([profile, matches]) => {
        if (ignore) return;
        setPlayer(profile);
        setHistory(matches);
      },
      (failure) => ignore || setError(failure.message),
    );
    return () => {
      ignore = true;
    };
  }, [path]);

  async function loadMore() {
    setError(null);
    try {
      const next = await api(`${path}/matches?skip=${history.matches.length}`);
      setHistory((current) => {
        const known = new Set(current.matches.map((match) => match.code));
        return { more: next.more, matches: [...current.matches, ...next.matches.filter((match) => !known.has(match.code))] };
      });
    } catch (failure) {
      setError(failure.message);
    }
  }

  if (!player) return <p className="notice" role="status">{error ?? 'Loading…'}</p>;
  return (
    <section className="profile">
      <h1>{player.username}</h1>
      {me?.username === player.username && <p><Link to="/password">Change your password</Link></p>}

      <dl className="numbers">
        <div><dt>Rating</dt><dd>{player.elo}</dd></div>
        <div><dt>Rank</dt><dd>{player.rank ? `#${player.rank}` : '–'}</dd></div>
        <div><dt>Against players</dt><dd><Tally {...player} /></dd></div>
      </dl>
      {player.games === 0 && <p className="muted">Everyone starts at 1200. The first match against another player sets a rank.</p>}

      {player.bots.length > 0 && (
        <>
          <h2>Against bots</h2>
          <dl className="numbers">
            {player.bots.map((record) => (
              <div key={record.bot}>
                <dt>{botName(record.bot)}</dt>
                <dd>{percent(record.score)}</dd>
                <dd className="small"><Tally {...record} /></dd>
              </div>
            ))}
          </dl>
        </>
      )}

      <h2>Match history</h2>
      {history.matches.length === 0 && <p className="muted">No finished matches yet.</p>}
      {history.matches.length > 0 && (
        <div className="table-page">
          <table>
            <thead>
              <tr><th>Result</th><th>Opponent</th><th>Played as</th><th>Ended by</th><th>Rating</th><th>Date</th><th>Moves</th></tr>
            </thead>
            <tbody>
              {history.matches.map((match) => (
                <tr key={match.code}>
                  <td><Result result={match.result} /></td>
                  <td>
                    {match.bot
                      ? <>{botName(match.bot)}{match.assisted && <span className="tag" title="You used analysis here. Only you can see this match, and it does not count for the leaderboard.">Analyzed</span>}</>
                      : <Link to={`/player/${match.opponent}`}>{match.opponent}</Link>}
                  </td>
                  <td>{match.color === 'w' ? 'White' : 'Black'}</td>
                  <td>{match.end_reason}</td>
                  <td>{match.rating_change === null ? '–' : signed(match.rating_change)}</td>
                  <td>{new Date(match.played_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</td>
                  <td><Link to={`/replay/${match.code}`}>Replay</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {history.more && <button onClick={loadMore}>Show more</button>}
    </section>
  );
}

export default function Player() {
  const { username } = useParams();
  return <Profile key={username} username={username} />;
}
