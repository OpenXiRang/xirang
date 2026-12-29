import { Branch } from '../art/Vignette';
import { BrushArrow } from '../art/Brush';
import { projects } from '../projects';
import { useRef } from 'react';
import Scene from '../art/Scene';
import type { Dict, Lang } from '../i18n';
import solve from '../data/solve.generated';
import budget from '../data/budget.generated';

type View = 'home' | 'guide' | 'reference' | 'topology' | 'budget';

export default function Home({ t, lang, onGo }: { t: Dict; lang: Lang; onGo: (v: View) => void }) {
  const inst = solve.instances[0];
  const maxMHz = Math.max(...budget.map((row) => row.fmax_mhz));
  const example = useRef<HTMLDivElement>(null);
  return (
    <>
      <section className="cover">
        <Scene />
        <div className="inscription">
          <h1>{t.hero.title}<span className="stamp" aria-hidden="true">{lang === 'en' ? '息壤' : '息'}</span></h1>
          <p className="subtitle">{t.hero.tag}</p>
          <div className="entries">
            <button onClick={() => onGo('guide')}>{t.hero.guide}<BrushArrow /></button>
            <button onClick={() => {
              example.current?.focus({ preventScroll: true });
              example.current?.scrollIntoView();
            }}>
              {t.hero.example}<i className="arrow down" />
            </button>
          </div>
        </div>
      </section>
      <div className="folio" ref={example} tabIndex={-1}>
        <section className="spread">
          <div>
            <h2>{t.solve.title}</h2>
            <p>{t.hero.lead}</p>
            <button className="brush-link" onClick={() => onGo('topology')}>{t.nav.topology}</button>
          </div>
          <div>
            <h3>XIR-Solved</h3>
            <p>{t.solve.lead}</p>
            <dl className="kv">
              <dt>{t.solve.top}</dt><dd>{solve.top}</dd>
              <dt>{t.solve.target}</dt><dd>{solve.target}</dd>
              <dt>{t.solve.bus}</dt><dd>{solve.bus}</dd>
              <dt>{t.solve.digest}</dt><dd>{solve.digest}</dd>
            </dl>
            <h3>{t.solve.instances} · {inst.name}</h3>
            <dl className="kv">
              {Object.entries(inst.values).map(([key, value]) => (
                <div key={key} style={{ display: 'contents' }}>
                  <dt>{key}</dt><dd>{String(value)}</dd>
                </div>
              ))}
            </dl>
          </div>
        </section>
        <section className="spread">
          <div>
            <h2>{t.budgetTeaser.title}</h2>
            <p>{t.budgetTeaser.lead}</p>
            <button className="brush-link" onClick={() => onGo('budget')}>{t.budgetTeaser.enter}</button>
          </div>
          <div className="peaks">
            {budget.map((row) => (
              <figure key={row.target}>
                <svg viewBox="0 0 130 122" aria-hidden="true">
                  <use href="#ridge" transform={`translate(0 120) scale(1 ${row.fmax_mhz / maxMHz})`} />
                </svg>
                <figcaption>
                  <strong>{row.fmax_mhz} MHz</strong>
                  {row.target}<br />{row.area} {row.unit}
                </figcaption>
              </figure>
            ))}
            <svg width="0" height="0" aria-hidden="true">
              <defs>
                <linearGradient id="jade" x1="0" x2="0" y1="0" y2="1">
                  <stop stopColor="var(--celadon)" />
                  <stop offset="1" stopColor="var(--paper)" />
                </linearGradient>
                <g id="ridge">
                  <path d="M0 0Q26-12 38-61T58-112C73-112 75-41 100-39L130 0Z" fill="url(#jade)" />
                  <path d="M9-3C39-19 54-102 58-112M74-47Q88-81 93-75T128-3" fill="none" stroke="var(--ochre)" />
                </g>
              </defs>
            </svg>
          </div>
        </section>
        <section className="related">
          <h2>{t.sister.title}</h2>
          <p>{t.sister.lead}</p>
          <a href={projects.shoumu}>
            <span className="brush-link">{t.sister.enter}</span>
            <Branch />
          </a>
        </section>
      </div>
    </>
  );
}
