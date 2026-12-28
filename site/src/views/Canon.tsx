import { useMemo, useState } from 'react';
import type { Dict } from '../i18n';
import cli from '../data/cli.generated';
import api from '../data/api.generated';
import diags from '../data/diag.generated';

export default function Canon({ t }: { t: Dict }) {
  const [q, setQ] = useState('');
  const key = q.trim().toLowerCase();

  const cliRows = useMemo(
    () =>
      key
        ? cli.filter((c) => c.name.includes(key) || c.help.toLowerCase().includes(key))
        : cli,
    [key],
  );
  const apiRows = useMemo(
    () =>
      (key
        ? api.filter(
            (a) =>
              a.name.toLowerCase().includes(key) ||
              a.module.toLowerCase().includes(key) ||
              a.pkg.includes(key),
          )
        : api
      ).slice(0, 260),
    [key],
  );
  const diagRows = useMemo(
    () =>
      key
        ? diags.filter((d) => d.code.toLowerCase().includes(key) || d.what.includes(q.trim()))
        : diags,
    [key, q],
  );

  return (
    <div>
      <section className="hero">
        <h1>{t.canon.title}</h1>
        <p className="lead">{t.canon.lead}</p>
        <input
          className="brush-input"
          value={q}
          placeholder={t.canon.search}
          onChange={(e) => setQ(e.target.value)}
          aria-label={t.canon.search}
        />
      </section>

      <section className="canon-block">
        <h3>
          {t.canon.cli}
          <span className="canon-meta">{t.canon.rows(cliRows.length)}</span>
        </h3>
        <div className="scroll-table">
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
                    {c.args.slice(0, 4).map((a) => (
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

      <section className="canon-block">
        <h3>
          {t.canon.api}
          <span className="canon-meta">{t.canon.rows(apiRows.length)}</span>
        </h3>
        <div className="scroll-table">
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

      <section className="canon-block">
        <h3>
          {t.canon.diag}
          <span className="canon-meta">{t.canon.rows(diagRows.length)}</span>
        </h3>
        <div className="scroll-table">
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
