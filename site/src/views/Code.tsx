import { useEffect, useRef, useState } from 'react';
import type { Dict } from '../i18n';
import { highlight, type Language } from './highlight';

type CodeProps = { t: Dict; text: string; language: Language };

export default function Code({ t, text, language }: CodeProps) {
  const [state, setState] = useState<'copy' | 'copied' | 'manual'>('copy');
  const code = useRef<HTMLElement>(null);
  useEffect(() => {
    if (state === 'copy') return;
    const timer = window.setTimeout(() => setState('copy'), 2000);
    return () => clearTimeout(timer);
  }, [state]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setState('copied');
    } catch {
      if (code.current) window.getSelection()?.selectAllChildren(code.current);
      setState('manual');
    }
  }

  return (
    <div className="sample">
      <pre tabIndex={0}><code ref={code} data-language={language}>{highlight(text, language)}</code></pre>
      <button className="copy" onClick={copy} title={t.code[state]} aria-label={t.code[state]}>
        <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
          {state === 'copied' ? <path d="M3 13l6 6L21 5" /> : <path d="M9 8h11v14H9zM5 16H3V2h11v3" />}
        </svg>
      </button>
      <span className="copy-hint" role="status">{state !== 'copy' && t.code[state]}</span>
    </div>
  );
}
