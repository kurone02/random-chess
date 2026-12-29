/** From best to worst, with the symbols that chess players use. */
export const RATINGS = {
  brilliant: { symbol: '!!', name: 'Brilliant', color: '#1fae93' },
  great: { symbol: '!', name: 'Great', color: '#5b8fc4' },
  best: { symbol: '★', name: 'Best', color: '#6fa63d' },
  good: { symbol: '✓', name: 'Good', color: '#86a06b' },
  inaccuracy: { symbol: '?!', name: 'Inaccuracy', color: '#d9a520' },
  mistake: { symbol: '?', name: 'Mistake', color: '#e07f35' },
  blunder: { symbol: '??', name: 'Blunder', color: '#d8382c' },
};

export function RatingIcon({ rating }) {
  const { symbol, name, color } = RATINGS[rating];
  return <span className="rating" style={{ background: color }} role="img" aria-label={name} title={name}>{symbol}</span>;
}

const percent = (chance) => `${Math.round(100 * Math.abs(chance))}%`;

/** What a rating means for the position that is shown. */
export function RatingNote({ judged, notation, working }) {
  if (!judged) return notation && working ? <p className="muted">Rating <strong>{notation}</strong>…</p> : null;
  const { rating, lost, luck } = judged;
  return (
    <p className="rated">
      {rating ? <RatingIcon rating={rating} /> : null}
      <span>
        <strong>{notation}</strong> {rating ? `is ${{ inaccuracy: 'an inaccuracy', mistake: 'a mistake', blunder: 'a blunder' }[rating] ?? rating}` : 'was the only option'}.
        {lost >= 0.01 && ` It gives away ${percent(lost)} of winning chances.`}
        {luck !== null && Math.abs(luck) >= 0.01 && ` The piece was ${luck > 0 ? 'lucky' : 'unlucky'}: ${luck > 0 ? '+' : '−'}${percent(luck)}.`}
      </span>
    </p>
  );
}
