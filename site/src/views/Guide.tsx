import { useEffect, useRef, useState } from 'react';
import type { Dict } from '../i18n';
import Code from './Code';

export default function Guide({ t }: { t: Dict }) {
  const [current, setCurrent] = useState(0);
  const chapters = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const steps = Array.from(chapters.current!.children);
    function track() {
      const root = document.documentElement;
      const start = parseFloat(getComputedStyle(root).scrollPaddingTop)
        + parseFloat(getComputedStyle(steps[0]).scrollMarginTop);
      const index = steps.filter(el => el.getBoundingClientRect().top <= start + 48).length - 1;
      if (window.scrollY + innerHeight >= root.scrollHeight - 1) {
        // Several of the last steps can share the same scroll position.
        const selected = steps.findIndex(el => el === document.activeElement
          && el.getBoundingClientRect().top >= start - 1);
        setCurrent(selected >= 0 ? selected : steps.length - 1);
      } else {
        setCurrent(Math.max(0, index));
      }
    }
    track();
    window.addEventListener('scroll', track, { passive: true });
    window.addEventListener('resize', track);
    return () => {
      window.removeEventListener('scroll', track);
      window.removeEventListener('resize', track);
    };
  }, [t]);

  function visit(i: number) {
    const step = chapters.current?.children[i];
    if (!(step instanceof HTMLElement)) return;
    setCurrent(i);
    step.focus({ preventScroll: true });
    step.scrollIntoView();
  }

  return (
    <div>
      <section className="hero">
        <h1>{t.guide.title}</h1>
        <p className="lead">{t.guide.lead}</p>
      </section>
      <div className="guide">
        <nav className="guide-index" aria-label={t.guide.title}>
          {t.guide.stations.map((step, i) => (
            <button key={step.cmd} onClick={() => visit(i)} aria-label={step.name}
              title={step.name} aria-current={i === current ? 'step' : undefined}>
              <span>{String(i + 1).padStart(2, '0')}</span>
              <span>{step.name}</span>
            </button>
          ))}
        </nav>
        <div ref={chapters}>
          {t.guide.stations.map((s, i) => (
            <article className="station" key={s.cmd} tabIndex={-1}>
              <h3><span className="idx">{String(i + 1).padStart(2, '0')}</span>{s.name}</h3>
              <Code t={t} language="shell" text={s.cmd} />
              <p>{s.note}</p>
            </article>
          ))}
        </div>
      </div>
    </div>
  );
}
