import type { Dict } from '../i18n';

export default function Guide({ t }: { t: Dict }) {
  return (
    <div>
      <section className="hero">
        <h1>{t.guide.title}</h1>
        <p className="lead">{t.guide.lead}</p>
      </section>
      {t.guide.stations.map((s, i) => (
        <article className="station" key={s.name}>
          <div className="idx">{String(i + 1).padStart(2, '0')}</div>
          <div className="body">
            <h3>{s.name}</h3>
            <pre>
              <code>{s.cmd}</code>
            </pre>
            <p>{s.note}</p>
          </div>
        </article>
      ))}
    </div>
  );
}
