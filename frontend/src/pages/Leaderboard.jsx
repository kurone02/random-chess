import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api } from '../api.js';
import { percent, Tally } from '../results.jsx';

const CATEGORIES = { rated: 'Players', easy: 'Easy bot', medium: 'Medium bot', hard: 'Hard bot', impossible: 'Impossible bot' };

export default function Leaderboard() {
  const [params] = useSearchParams();
  const wanted = params.get('category');
  const category = Object.hasOwn(CATEGORIES, wanted) ? wanted : 'rated';
  const [loaded, setLoaded] = useState(null); // { category, players }
  const [error, setError] = useState(null);

  useEffect(() => {
    let ignore = false;
    setError(null);
    api(`/leaderboard?category=${category}`).then(
      (players) => ignore || setLoaded({ category, players }),
      (failure) => ignore || setError(failure.message),
    );
    return () => {
      ignore = true;
    };
  }, [category]);

  const players = loaded?.category === category ? loaded.players : null;
  const rated = category === 'rated';
  return (
    <section>
      <h1>Leaderboard</h1>
      <nav className="tabs" aria-label="Leaderboard category">
        {Object.entries(CATEGORIES).map(([key, name]) => (
          <Link key={key} to={key === 'rated' ? '/leaderboard' : `/leaderboard?category=${key}`} aria-current={key === category ? 'page' : undefined}>
            {name}
          </Link>
        ))}
      </nav>
      <p className="muted">
        {rated
          ? 'Matches between players, ranked by rating.'
          : 'Points per game against this bot: 1 for a win, half for a draw. You are ranked after 5 games.'}
      </p>
      {error && <p className="error" role="alert">{error}</p>}
      {players?.length === 0 && <p className="muted">Nobody has finished a match here yet.</p>}
      {players?.length > 0 && (
        <div className="table-page">
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>Player</th>
                {rated ? <th>Rating</th> : <><th>Score</th><th>Points</th></>}
                <th>Results</th>
              </tr>
            </thead>
            <tbody>
              {players.map((player, index) => (
                <tr key={player.username}>
                  <td>{rated || player.ranked ? index + 1 : '–'}</td>
                  <td><Link to={`/player/${player.username}`}>{player.username}</Link></td>
                  {rated
                    ? <td>{player.elo}</td>
                    : <><td>{percent(player.score)}</td><td>{player.points} / {player.games}</td></>}
                  <td><Tally {...player} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
