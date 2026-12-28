import type { Dict, Lang } from '../i18n';
import solve from '../data/solve.generated';
import budget from '../data/budget.generated';

type View = 'home' | 'guide' | 'reference' | 'topology' | 'budget';

function Peak({ row }: { row: (typeof budget)[number] }) {
  const h = 40 + (row.fmax_mhz / 110) * 96;
  const w = 64 + Math.min(1, Math.log10(row.area + 1) / 5.2) * 56;
  const cx = 90;
  return (
    <figure className="peak">
      <svg viewBox="0 0 180 150" aria-hidden="true">
        <defs>
          <linearGradient id={`pk-${row.target}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="var(--celadon)" stopOpacity=".72" />
            <stop offset="1" stopColor="var(--celadon)" stopOpacity=".08" />
          </linearGradient>
        </defs>
        <path
          d={`M ${cx - w} 132 C ${cx - w * 0.62} 128 ${cx - w * 0.4} ${146 - h} ${cx} ${142 - h} C ${cx + w * 0.38} ${148 - h} ${cx + w * 0.6} 126 ${cx + w} 132 Z`}
          fill={`url(#pk-${row.target})`}
        />
        <path
          d={`M ${cx - w} 132 C ${cx - w * 0.62} 128 ${cx - w * 0.4} ${146 - h} ${cx} ${142 - h} C ${cx + w * 0.38} ${148 - h} ${cx + w * 0.6} 126 ${cx + w} 132 Z`}
          fill="none"
          stroke="var(--celadon)"
          strokeOpacity=".5"
          strokeWidth="1.4"
        />
        <ellipse cx={cx} cy={134} rx={w * 0.92} ry="5" fill="var(--mist)" />
      </svg>
      <figcaption>
        <span className="num">{row.fmax_mhz} MHz</span>
        {row.target} · {row.area} {row.unit}
      </figcaption>
    </figure>
  );
}

export default function Home({ t, lang, onGo }: { t: Dict; lang: Lang; onGo: (v: View) => void }) {
  const inst = solve.instances[0];
  return (
    <div>
      <section className="hero">
        <h1>
          {t.hero.title}
          <span className="zh-name">{t.hero.zh}</span>
        </h1>
        <p className="lead">{t.hero.lead}</p>
        <div className="actions">
          <a className="brush-link" href="https://github.com/OpenXiRang/xirang">
            {t.hero.repo}
          </a>
          <button className="brush-link" onClick={() => onGo('guide')}>
            {t.hero.guide}
          </button>
          <button className="brush-link" onClick={() => onGo('reference')}>
            {t.hero.canon}
          </button>
        </div>
      </section>

      <section className="sec">
        <h2>
          <i className="seal-dot" />
          {t.solve.title}
        </h2>
        <p className="lead">{t.solve.lead}</p>
        <div className="grid-2">
          <div className="stele">
            <h3>XIR-Solved</h3>
            <dl className="kv">
              <dt>{t.solve.top}</dt>
              <dd>{solve.top}</dd>
              <dt>{t.solve.target}</dt>
              <dd>{solve.target}</dd>
              <dt>{t.solve.bus}</dt>
              <dd>{solve.bus}</dd>
              <dt>{t.solve.digest}</dt>
              <dd>{solve.digest}</dd>
            </dl>
          </div>
          <div className="stele">
            <h3>
              {t.solve.instances} · {inst.name}
            </h3>
            <dl className="kv">
              {Object.entries(inst.values).map(([k, v]) => (
                <div key={k} style={{ display: 'contents' }}>
                  <dt>{k}</dt>
                  <dd>{String(v)}</dd>
                </div>
              ))}
            </dl>
            <p style={{ marginTop: '1em', color: 'var(--ink-faint)', fontSize: '.86em' }}>
              {lang === 'zh' ? '输出为 ran solve --json 原文。' : 'Verbatim output of ran solve --json.'}
            </p>
          </div>
        </div>
      </section>

      <section className="sec">
        <h2>
          <i className="seal-dot" />
          {t.budgetTeaser.title}
        </h2>
        <p className="lead">{t.budgetTeaser.lead}</p>
        <div className="stele">
          <div className="peaks">
            {budget.map((row) => (
              <Peak key={row.target} row={row} />
            ))}
          </div>
          <div style={{ marginTop: '18px' }}>
            <button className="brush-link" onClick={() => onGo('budget')}>
              {t.budgetTeaser.enter}
            </button>
          </div>
        </div>
      </section>

      <section className="sec">
        <h2>
          <i className="seal-dot" />
          {t.sister.title}
        </h2>
        <p className="lead">{t.sister.lead}</p>
        <a className="brush-link" href="https://openxirang.github.io/shoumu/">
          {t.sister.enter}
        </a>
      </section>
    </div>
  );
}
