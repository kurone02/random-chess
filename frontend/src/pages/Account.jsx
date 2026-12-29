import { useState } from 'react';
import { Link, Navigate, useSearchParams } from 'react-router-dom';
import { api } from '../api.js';
import { useSession } from '../session.jsx';

export default function Account({ isNew = false }) {
  const { me, refresh } = useSession();
  const [params] = useSearchParams();
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  // Only ever return to a match page, never to an address someone put in the link.
  const requested = params.get('next') ?? '';
  const next = /^\/match\/\w+$/.test(requested) ? requested : '/';
  const query = next === '/' ? '' : `?next=${encodeURIComponent(next)}`;

  if (me) return <Navigate to={next} replace />;

  async function submit(event) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api(isNew ? '/register' : '/login', {
        method: 'POST',
        body: { username: form.get('username'), password: form.get('password') },
      });
      await refresh();
    } catch (failure) {
      setError(failure.message);
      setBusy(false);
    }
  }

  return (
    <section className="narrow">
      <h1>{isNew ? 'Create an account' : 'Sign in'}</h1>
      <form className="stack" onSubmit={submit}>
        <label>
          Username
          <input
            name="username"
            autoComplete="username"
            required
            autoFocus
            {...(isNew && { minLength: 3, maxLength: 20, pattern: '[A-Za-z0-9_\\-]+' })}
          />
          {isNew && <small>3 to 20 letters, numbers, dashes or underscores</small>}
        </label>
        <label>
          Password
          <input
            name="password"
            type="password"
            autoComplete={isNew ? 'new-password' : 'current-password'}
            required
            minLength={isNew ? 8 : undefined}
          />
          {isNew && <small>At least 8 characters</small>}
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{isNew ? 'Create account' : 'Sign in'}</button>
      </form>
      <p>
        {isNew ? 'Already have an account? ' : 'New here? '}
        <Link to={(isNew ? '/signin' : '/signup') + query}>{isNew ? 'Sign in' : 'Create an account'}</Link>
      </p>
    </section>
  );
}
