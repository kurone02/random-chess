const RESULTS = {
  win: { icon: '🏆', one: 'Won', many: 'won' },
  draw: { icon: '🤝', one: 'Draw', many: 'drawn' },
  loss: { icon: '💀', one: 'Lost', many: 'lost' },
};

export function Result({ result }) {
  return <><span aria-hidden="true">{RESULTS[result].icon}</span> {RESULTS[result].one}</>;
}

/** Such as 🏆 3 🤝 1 💀 2. */
export function Tally({ wins, draws, losses }) {
  return (
    <span className="tally">
      {[['win', wins], ['draw', draws], ['loss', losses]].map(([result, count]) => (
        <span key={result} title={`${count} ${RESULTS[result].many}`} aria-label={`${count} ${RESULTS[result].many}`} role="img">
          {RESULTS[result].icon} {count}
        </span>
      ))}
    </span>
  );
}

export const percent = (score) => `${Math.round(score * 100)}%`;
export const botName = (level) => `${level[0].toUpperCase()}${level.slice(1)} bot`;
