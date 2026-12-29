import { useEffect, useState } from 'react';

const LOW_SECONDS = 20;

function format(seconds) {
  if (seconds < LOW_SECONDS) return `0:${(Math.floor(seconds * 10) / 10).toFixed(1).padStart(4, '0')}`;
  const whole = Math.floor(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

/** Counts down from the server's last value. The server alone decides when time is up. */
export default function Clock({ seconds, since, running, label }) {
  const [now, setNow] = useState(since);

  useEffect(() => {
    if (!running) return undefined;
    const tick = () => setNow(performance.now());
    tick();
    const timer = setInterval(tick, 100);
    return () => clearInterval(timer);
  }, [running, since]);

  const left = running ? Math.max(0, seconds - Math.max(0, now - since) / 1000) : seconds;
  const classes = ['clock', running && 'running', left < LOW_SECONDS && 'low'].filter(Boolean).join(' ');
  return <span className={classes} role="timer" aria-label={label}>{format(left)}</span>;
}
