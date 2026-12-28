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
    <svg className="logo-mark" viewBox="0 0 1024 1024" role="img" aria-label="XiRang">
      <path
        fill="currentColor"
        fillRule="evenodd"
        d="M128 688C168 598 228 478 298 378C348 298 388 218 448 194C510 170 542 278 578 370C604 436 632 460 666 418C704 372 750 352 800 398C852 446 892 538 918 616L884 656C858 584 822 514 786 488C752 464 722 476 694 518C666 560 640 574 612 546C586 520 564 456 538 406C510 352 488 320 462 328C430 338 400 442 364 542C322 646 254 708 176 738L152 706ZM168 556C168 528 192 512 218 522C230 504 258 502 272 518C288 502 316 504 328 522C348 538 348 570 328 584C298 598 232 600 190 592C172 588 168 572 168 556ZM836 520C836 496 858 482 880 492C892 476 918 476 928 492C946 506 946 534 928 548C904 560 862 562 834 554C822 550 822 530 836 520ZM258 838C252 812 278 796 304 806C316 790 344 788 358 802C372 786 402 786 414 802C430 788 458 792 466 810C486 800 512 806 518 824C548 818 574 832 574 852C520 866 420 872 330 866C282 862 258 854 258 838ZM676 252C672 232 692 220 710 228C718 212 742 208 756 220C772 208 796 212 802 230C818 232 826 246 818 256C792 266 728 268 694 260C680 258 674 256 676 252Z"
      />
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
          <span className="brand-latin">{t.hero.zh}</span>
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
