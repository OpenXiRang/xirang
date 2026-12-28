import { useState } from 'react';
import Scene from './art/Scene';
import { dict, type Lang } from './i18n';
import { useLang, useTheme } from './theme';
import Home from './views/Home';
import Guide from './views/Guide';
import Canon from './views/Canon';
import Vista from './views/Vista';
import Anvil from './views/Anvil';
import './styles/base.css';
import './styles/scroll.css';
import './styles/scene.css';
import './styles/app.css';
import './styles/content.css';

const VIEWS = ['home', 'guide', 'reference', 'topology', 'budget'] as const;
type ViewId = (typeof VIEWS)[number];

function Logo() {
  return (
    <svg className="logo-mark" viewBox="0 0 1024 1024" fill="currentColor" aria-hidden="true">
      <path d="M47 727C246 619 301 170 442 139C540 118 558 491 724 597C548 561 486 337 439 334C376 330 305 729 47 727Z" />
      <path d="M639 419C679 351 714 303 756 317C828 341 848 565 981 641C801 617 772 446 731 442C706 439 693 466 680 488Z" />
      <path d="M125 785C342 747 331 541 515 571C580 581 611 623 613 656C556 603 452 633 459 689C470 788 842 653 943 697C645 730 608 902 299 855C495 841 561 801 583 789C343 823 357 733 362 697C333 736 256 799 125 785Z" />
      <circle cx="613" cy="215" r="65" fill="#c84a31" />
    </svg>
  );
}

export default function App() {
  const [view, setView] = useState<ViewId>('home');
  const theme = useTheme();
  const [lang, setLang] = useLang();
  const t = dict[lang as Lang];
  const navKey = { home: 'home', guide: 'guide', reference: 'reference', topology: 'topology', budget: 'budget' } as const;

  return (
    <div className="app">
      <Scene />
      <header className="masthead">
        <a className="brand" href="https://openxirang.github.io/xirang/">
          <Logo />
          <span className="brand-name">{t.hero.title}</span>
          <span className="brand-latin">- {t.hero.zh}</span>
        </a>
        <span className="brand-tag">{t.hero.tag}</span>
        <div className="celestial" role="group" aria-label="appearance">
          <button
            className="seal-btn"
            aria-label="theme"
            aria-pressed={theme.mode === 'dark'}
            title={theme.mode}
            onClick={() => theme.toggle()}
          >
            {t.theme[theme.mode]}
          </button>
          <button
            className="seal-btn"
            aria-label="language"
            onClick={() => setLang(lang === 'en' ? 'zh' : 'en')}
          >
            {lang === 'en' ? '中' : 'EN'}
          </button>
        </div>
      </header>

      <nav className="ridge-nav" aria-label="views">
        {VIEWS.map((v) => (
          <button
            key={v}
            className="tag"
            data-active={view === v}
            title={t.navTitle[navKey[v]]}
            onClick={() => setView(v)}
          >
            {t.nav[navKey[v]]}
            <i className="dot" />
          </button>
        ))}
      </nav>

      <main className="stage">
        <section className="view" key={view}>
          {view === 'home' && <Home t={t} lang={lang} onGo={setView} />}
          {view === 'guide' && <Guide t={t} />}
          {view === 'reference' && <Canon t={t} />}
          {view === 'topology' && <Vista t={t} />}
          {view === 'budget' && <Anvil t={t} />}
        </section>
        <footer className="foot">
          <a href="https://github.com/OpenXiRang/xirang">GitHub</a>
          <a href="https://github.com/OpenXiRang">{t.foot.org}</a>
          <a href="https://openxirang.github.io/shoumu/">{t.foot.sister}</a>
          <a href="https://github.com/OpenXiRang/xrspec">{t.foot.spec}</a>
          <span className="foot-license">{t.foot.license}</span>
        </footer>
      </main>
    </div>
  );
}
