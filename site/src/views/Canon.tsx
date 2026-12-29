import { useMemo, useState } from 'react';
import type { Dict } from '../i18n';
import cli from '../data/cli.generated';
import api from '../data/api.generated';
import diags from '../data/diag.generated';

function showSection(id: string) {
  const section = document.getElementById(id);
  section?.querySelector<HTMLElement>('.scroll-table')?.focus({ preventScroll: true });
  section?.scrollIntoView();
}

export default function Canon({ t }: { t: Dict }) {
  const [q, setQ] = useState('');
  const key = q.trim().toLowerCase();

  const cliRows = useMemo(
    () =>
      key
        ? cli.filter((c) => [c.name, c.help, ...c.args.map(a => a.flags)]
            .some(v => v.toLowerCase().includes(key)))
        : cli,
    [key],
  );
  const apiRows = useMemo(
    () =>
      key
        ? api.filter((a) => [a.name, a.module, a.pkg].some((v) => v.toLowerCase().includes(key)))
        : api,
    [key],
  );
  const diagRows = useMemo(
    () =>
      key
        ? diags.filter((d) => d.code.toLowerCase().includes(key) || d.what.toLowerCase().includes(key))
        : diags,
    [key],
  );

  const sections = [
    ['cli', t.canon.cli, cliRows.length],
    ['api', t.canon.api, apiRows.length],
    ['diag', t.canon.diag, diagRows.length],
  ] as const;

  return (
    <div>
      <section className="hero">
        <h1>{t.canon.title}</h1>
        <p className="lead">{t.canon.lead}</p>
        <label className="search">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
            <circle cx="10" cy="10" r="7.2" /><path d="m15 15 6 6" />
          </svg>
          <input type="search" className="brush-input" value={q}
            placeholder={t.canon.search} aria-label={t.canon.search}
            onChange={(e) => setQ(e.target.value)} />
        </label>
        <div className="sections" aria-live="polite">
          {sections.map(([id, name, count]) => (
            <button key={id} disabled={!count}
              onClick={() => showSection(id)}>
              {name} <span>{count}</span>
            </button>
          ))}
        </div>
        {!sections.some(([, , count]) => count) && <p role="status">{t.canon.none}</p>}
      </section>

      <section id="cli" className="canon-block" hidden={!cliRows.length}>
        <h3 id="cli-title">
          {t.canon.cli}
          <span className="canon-meta">{t.canon.rows(cliRows.length)}</span>
        </h3>
        <div className="scroll-table" role="region" aria-labelledby="cli-title" tabIndex={0} key={key}>
          <table>
            <thead>
              <tr>
                <th>{t.canon.symbol}</th>
                <th>{t.canon.help}</th>
                <th>{t.canon.args}</th>
              </tr>
            </thead>
            <tbody>
              {cliRows.map((c) => (
                <tr key={c.name}>
                  <td className="cmd-name">ran {c.name}</td>
                  <td>{c.help}</td>
                  <td>
                    {c.args.map((a) => (
                      <div className="arg-flags" key={a.flags}>
                        {a.flags}
                      </div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section id="api" className="canon-block" hidden={!apiRows.length}>
        <h3 id="api-title">
          {t.canon.api}
          <span className="canon-meta">{t.canon.rows(apiRows.length)}</span>
        </h3>
        <div className="scroll-table" role="region" aria-labelledby="api-title" tabIndex={0} key={key}>
          <table>
            <thead>
              <tr>
                <th>{t.canon.symbol}</th>
                <th>{t.canon.module}</th>
              </tr>
            </thead>
            <tbody>
              {apiRows.map((a) => (
                <tr key={`${a.pkg}.${a.module}.${a.name}`}>
                  <td className="cmd-name">{a.name}</td>
                  <td className="arg-flags">
                    {a.pkg}/{a.module}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section id="diag" className="canon-block" hidden={!diagRows.length}>
        <h3 id="diag-title">
          {t.canon.diag}
          <span className="canon-meta">{t.canon.rows(diagRows.length)}</span>
        </h3>
        <div className="scroll-table" role="region" aria-labelledby="diag-title" tabIndex={0} key={key}>
          <table>
            <thead>
              <tr>
                <th>{t.canon.code}</th>
                <th>{t.canon.level}</th>
                <th>{t.canon.meaning}</th>
              </tr>
            </thead>
            <tbody>
              {diagRows.map((d) => (
                <tr key={d.code}>
                  <td className="cmd-name">{d.code}</td>
                  <td className={d.level === 'error' ? 'level-1' : d.level === 'warn' ? 'level-2' : 'level-3'}>
                    {d.level}
                  </td>
                  <td>{d.what}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
