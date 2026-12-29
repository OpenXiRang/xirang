import { useState } from 'react';
import budget from '../data/budget.generated';
import type { Dict } from '../i18n';

// Compare only like units. Different targets report area in different units.
const metrics = [
  { key: 'fmax_mhz', name: 'frequency', unit: 'MHz' },
  { key: 'power_mw', name: 'power', unit: 'mW' },
] as const;

export default function Ridges({ t }: { t: Dict }) {
  const [metric, setMetric] = useState<(typeof metrics)[number]>(metrics[0]);
  const max = Math.max(...budget.map(row => row[metric.key]));
  return (
    <div className="ridges">
      <div className="measures" role="group" aria-label={t.budgetTeaser.title}>
        {metrics.map(m => (
          <button key={m.key} aria-pressed={m === metric} onClick={() => setMetric(m)}>
            {t.budgetTeaser[m.name]}
          </button>
        ))}
      </div>
      <div className="peaks" aria-live="polite">
        {budget.map((row, i) => (
          <figure key={row.target}>
            <svg viewBox="0 0 130 128" aria-hidden="true">
              <g className="ridge" style={{ transform: 'scaleY(' + row[metric.key] / max + ')' }}>
                <use href="#ridge" transform={i % 2 ? 'translate(130 0) scale(-1 1)' : undefined} />
              </g>
            </svg>
            <figcaption>
              <strong>{row[metric.key]} {metric.unit}</strong>
              {row.target}<br />{row.area} {row.unit}
            </figcaption>
          </figure>
        ))}
        <svg width="0" height="0" aria-hidden="true">
          <defs>
            <linearGradient id="jade" x1="0" x2="0" y1="0" y2="1">
              <stop stopColor="var(--celadon)" />
              <stop offset="1" stopColor="var(--celadon)" stopOpacity="0" />
            </linearGradient>
            <g id="ridge">
              <path d="M0 120C33 105 21 58 44 59C54 56 53 8 64 8C76 8 72 63 85 65Q98 71 102 93L130 120Z" fill="url(#jade)" />
              <path d="M25 102L46 69Q58 59 64 9Q61 57 69 77Q56 48 52 84L53 73Z" fill="var(--paper)" opacity=".5" />
              <path d="M11 113C44 95 36 58 56 64M66 96C78 79 81 43 91 46S102 105 126 113" fill="none" stroke="var(--ochre)" />
              <path d="M2 95Q84 94 78 89Q72 86 69 90Q68 94 122 87Q94 94 51 95Z" fill="var(--paper)" />
            </g>
          </defs>
        </svg>
      </div>
    </div>
  );
}
