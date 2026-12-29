import type { ReactNode } from 'react';

// Earlier rules win at the same offset, so quoted text keeps its own colour.
function grammar(rules: Record<string, RegExp>) {
  return new RegExp(Object.entries(rules)
    .map(([kind, rule]) => '(?<' + kind + '>' + rule.source + ')')
    .join('|'), 'gm');
}

const quoted = /"(?:\\.|[^"\\])*"/;
const shell = grammar({
  string: /"(?:\\.|[^"\\])*"|'[^']*'|(?:git\+)?https?:\/\/\S+/,
  keyword: /(?:^|(?<=&& ))(?:ran|uv|smu)\b/,
  name: /(?<=\b(?:ran|smu|uv) )[\w-]+|(?<=\b(?:tool|probe) )[\w-]+/,
  option: /(?<!\S)--?[\w-]+/,
  number: /\b(?:0x[\da-fA-F]+|\d+)\b/,
  operator: /&&|->|=/,
});
const json = grammar({
  key: /"(?:\\.|[^"\\])*"(?=\s*:)/,
  string: quoted,
  keyword: /\b(?:true|false|null)\b/,
  number: /-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/,
});

const grammars = { shell, json };

export type Language = keyof typeof grammars;

// Render slices of the source as text nodes. Keep all whitespace and markup literal.
export function highlight(text: string, language: Language) {
  const rules = grammars[language];
  const nodes: ReactNode[] = [];
  let offset = 0;
  for (const match of text.matchAll(rules)) {
    const start = match.index;
    if (start > offset) nodes.push(text.slice(offset, start));
    const groups = match.groups!;
    const kind = Object.keys(groups).find(key => groups[key] !== undefined);
    nodes.push(<span className={'tok-' + kind} key={start}>{match[0]}</span>);
    offset = start + match[0].length;
  }
  nodes.push(text.slice(offset));
  return nodes;
}
