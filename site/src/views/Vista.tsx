import { BrushArrow } from '../art/Brush';
import { projects } from '../projects';
import type { Dict } from '../i18n';
import meta from '../data/meta.generated';

export default function Vista({ t }: { t: Dict }) {
  return (
    <div>
      <section className="hero">
        <h1>{t.vista.title}</h1>
        <p className="lead">{t.vista.lead}</p>
      </section>

      <section className="sec">
        <ul className="layer-map">
          {t.vista.layers.map((l) => (
            <li key={l.id}>
              <a href={projects.world + '?layer=' + encodeURIComponent(l.id)}
                title={t.vista.catalog + ' ' + l.id}>
                <span className="lid">{l.id}</span>
                <span className="note">{l.note}</span>
                <BrushArrow />
              </a>
            </li>
          ))}
        </ul>
      </section>

      <section className="sec">
        <h2>
          <i className="seal-dot" />
          {t.vista.waist}
        </h2>
        <ul className="tag-list">
          {meta.waist.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      </section>

      <section className="sec">
        <h2>
          <i className="seal-dot" />
          {t.vista.contracts}
        </h2>
        <div className="grid-2">
          {meta.contracts.map((c) => (
            <div className="stele" key={c.id}>
              <h3>
                {c.id} · {c.name}
              </h3>
              <p style={{ color: 'var(--ink-soft)', fontWeight: 300 }}>{c.what}</p>
              <p className="arg-flags" style={{ marginTop: '.8em' }}>
                {c.where}
              </p>
            </div>
          ))}
        </div>
      </section>

      <section className="sec">
        <h2>
          <i className="seal-dot" />
          {t.vista.langs}
        </h2>
        <ul className="tag-list">
          {meta.langs.map((l) => (
            <li key={l}>{l}</li>
          ))}
        </ul>
      </section>
    </div>
  );
}
