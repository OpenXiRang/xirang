import { useEffect, useRef } from 'react';

/** Living-ink landscape: layered washes, drifting mist, birds. Theme-aware via CSS vars. */
export default function Scene() {
  const ref = useRef<SVGSVGElement>(null);

  useEffect(() => {
    const svg = ref.current;
    if (!svg) return;
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    let raf = 0;
    const onScroll = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        const y = window.scrollY;
        svg.style.setProperty('--par', `${y * 0.06}px`);
        svg.style.setProperty('--par-far', `${y * 0.025}px`);
      });
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => {
      window.removeEventListener('scroll', onScroll);
      cancelAnimationFrame(raf);
    };
  }, []);

  return (
    <svg
      ref={ref}
      className="scene"
      viewBox="0 0 1600 1000"
      preserveAspectRatio="xMidYMax slice"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id="far" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="var(--celadon-2)" stopOpacity=".38" />
          <stop offset="1" stopColor="var(--celadon-2)" stopOpacity=".03" />
        </linearGradient>
        <linearGradient id="mid" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="var(--celadon)" stopOpacity=".52" />
          <stop offset="1" stopColor="var(--celadon)" stopOpacity=".05" />
        </linearGradient>
        <linearGradient id="near" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="var(--ink)" stopOpacity=".62" />
          <stop offset="1" stopColor="var(--ink)" stopOpacity=".06" />
        </linearGradient>
        <radialGradient id="sun" cx=".5" cy=".5" r=".5">
          <stop offset="0" stopColor="var(--ochre)" stopOpacity=".38" />
          <stop offset="1" stopColor="var(--ochre)" stopOpacity="0" />
        </radialGradient>
        <filter id="brush" x="-8%" y="-8%" width="116%" height="116%">
          <feTurbulence type="fractalNoise" baseFrequency=".022" numOctaves="3" seed="7" result="n" />
          <feDisplacementMap in="SourceGraphic" in2="n" scale="16" xChannelSelector="R" yChannelSelector="G" />
        </filter>
        <filter id="brush-soft" x="-8%" y="-8%" width="116%" height="116%">
          <feTurbulence type="fractalNoise" baseFrequency=".028" numOctaves="2" seed="21" result="n" />
          <feDisplacementMap in="SourceGraphic" in2="n" scale="10" xChannelSelector="R" yChannelSelector="G" />
        </filter>
        <filter id="mist" x="-30%" y="-60%" width="160%" height="220%">
          <feGaussianBlur stdDeviation="18" />
        </filter>
      </defs>

      <circle cx="1330" cy="180" r="130" fill="url(#sun)" />
      <circle cx="1330" cy="180" r="42" fill="var(--ochre)" opacity=".22" />

      <g className="par-far" filter="url(#brush-soft)">
        <path
          fill="url(#far)"
          d="M-40 660 C 140 560 280 470 440 452 C 600 434 700 500 860 486 C 1020 472 1160 400 1320 416 C 1460 430 1560 500 1660 480 L 1660 1020 L -40 1020 Z"
        />
      </g>

      <g className="par" filter="url(#brush)">
        <path
          fill="url(#mid)"
          d="M-40 820 C 90 792 170 660 260 560 C 330 482 390 360 480 322 C 560 288 616 390 672 470 C 716 532 760 556 812 502 C 872 440 940 412 1016 464 C 1104 524 1180 640 1272 704 C 1380 780 1520 792 1660 770 L 1660 1020 L -40 1020 Z"
        />
        <path
          fill="none"
          stroke="var(--paper)"
          strokeOpacity=".5"
          strokeWidth="2"
          d="M 262 566 C 300 520 356 512 392 542 C 420 500 470 496 502 528 C 470 556 416 574 356 572 C 306 570 272 588 262 566 Z M 1042 476 C 1078 438 1128 436 1158 466 C 1182 432 1226 432 1250 462 C 1214 488 1152 502 1092 496 C 1062 492 1046 486 1042 476 Z"
        />
      </g>

      <g className="par" filter="url(#brush-soft)">
        <path
          fill="url(#near)"
          d="M-40 940 C 140 916 260 848 420 836 C 580 824 700 866 860 858 C 1020 850 1180 810 1340 826 C 1480 840 1580 882 1660 870 L 1660 1020 L -40 1020 Z"
        />
      </g>

      <g fill="var(--paper)" filter="url(#mist)" opacity=".55">
        <ellipse cx="520" cy="620" rx="360" ry="22" className="drift a1" />
        <ellipse cx="1060" cy="700" rx="330" ry="20" className="drift a2" />
        <ellipse cx="760" cy="520" rx="290" ry="16" className="drift a3" />
      </g>

      <g fill="none" stroke="var(--ink)" strokeWidth="2.4" strokeLinecap="round" opacity=".62">
        <path className="bird b1" d="M 690 300 q 9 -10 17 0 q 8 -10 17 0" />
        <path className="bird b2" d="M 760 262 q 8 -9 15 0 q 7 -9 15 0" />
        <path className="bird b3" d="M 838 322 q 7 -8 13 0 q 6 -8 13 0" />
      </g>
    </svg>
  );
}
