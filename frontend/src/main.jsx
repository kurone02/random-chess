import { createRoot } from 'react-dom/client';
import { BrowserRouter, Link, NavLink, Route, Routes, useNavigate } from 'react-router-dom';
import { api } from './api.js';
import Account from './pages/Account.jsx';
import Admin from './pages/Admin.jsx';
import Home from './pages/Home.jsx';
import Leaderboard from './pages/Leaderboard.jsx';
import Match from './pages/Match.jsx';
import Password from './pages/Password.jsx';
import Player from './pages/Player.jsx';
import Replay from './pages/Replay.jsx';
import Watch from './pages/Watch.jsx';
import { SessionProvider, useSession } from './session.jsx';
import './style.css';

function Header() {
  const { me, refresh } = useSession();
  const navigate = useNavigate();

  async function signOut() {
    await api('/logout', { method: 'POST' }).catch(() => {});
    await refresh();
    navigate('/');
  }

  return (
    <header className="site-header">
      <Link className="brand" to="/">
        <img src="/logo.png" alt="" width="30" height="36" />
        Random Chess
      </Link>
      <nav>
        <NavLink to="/watch">Watch</NavLink>
        <NavLink to="/leaderboard">Leaderboard</NavLink>
        {me?.is_admin && <NavLink to="/admin">Admin</NavLink>}
        {me && (
          <>
            <NavLink className="who" to={`/player/${me.username}`} title="Your profile">{me.username}</NavLink>
            <button className="link" onClick={signOut}>Sign out</button>
          </>
        )}
        {me === null && <NavLink to="/signin">Sign in</NavLink>}
      </nav>
    </header>
  );
}

function App() {
  const { me } = useSession();
  return (
    <>
      <Header />
      <main>
        {me?.password_is_temporary && (
          <p className="banner">You signed in with a temporary password. <Link to="/password">Choose your own</Link></p>
        )}
        {me === undefined ? null : (
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/leaderboard" element={<Leaderboard />} />
            <Route path="/signin" element={<Account key="signin" />} />
            <Route path="/signup" element={<Account key="signup" isNew />} />
            <Route path="/player/:username" element={<Player />} />
            <Route path="/password" element={<Password />} />
            <Route path="/admin" element={<Admin />} />
            <Route path="/watch" element={<Watch />} />
            <Route path="/replay/:code" element={<Replay />} />
            <Route path="/match/:code" element={<Match />} />
            <Route path="*" element={<p className="notice">This page does not exist. <Link to="/">Go home</Link></p>} />
          </Routes>
        )}
      </main>
    </>
  );
}

createRoot(document.getElementById('root')).render(
  <BrowserRouter>
    <SessionProvider>
      <App />
    </SessionProvider>
  </BrowserRouter>,
);
