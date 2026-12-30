import {useEffect, useRef, type ReactNode} from 'react';

interface CodeViewerProps {
  content: string;
  language?: string;
  maxHeightClass?: string;
  highlightLine?: number;
  highlightStartLine?: number;
  highlightEndLine?: number;
  scrollKey?: number;
}

const PY_KEYWORDS = new Set([
  'from', 'import', 'def', 'class', 'return', 'if', 'elif', 'else', 'for', 'while',
  'in', 'not', 'and', 'or', 'try', 'except', 'finally', 'with', 'as', 'raise',
  'pass', 'continue', 'break', 'async', 'await', 'yield', 'lambda', 'True', 'False',
  'None', 'assert', 'del', 'is',
]);

const JS_KEYWORDS = new Set([
  'import', 'export', 'from', 'default', 'function', 'class', 'extends', 'const', 'let',
  'var', 'return', 'if', 'else', 'for', 'while', 'do', 'switch', 'case', 'break',
  'continue', 'try', 'catch', 'finally', 'throw', 'new', 'this', 'super', 'async',
  'await', 'yield', 'typeof', 'instanceof', 'in', 'of', 'true', 'false', 'null', 'undefined',
]);

function highlightPythonLine(line: string, keyPrefix: number): ReactNode[] {
  const nodes: ReactNode[] = [];
  const trimmedStart = line.search(/\S/);
  if (trimmedStart >= 0 && line[trimmedStart] === '#') {
    return [<span key={`${keyPrefix}-c`} className="text-slate-500 italic">{line}</span>];
  }
  const pattern =
    /(""".*?"""|'''.*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|#.*$|@[A-Za-z_][A-Za-z0-9_.]*|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g;

  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let tokenIdx = 0;

  while ((match = pattern.exec(line)) !== null) {
    if (match.index > lastIndex) nodes.push(line.slice(lastIndex, match.index));
    const token = match[0];
    if (token.startsWith('#')) {
      nodes.push(<span key={`${keyPrefix}-t-${tokenIdx}`} className="text-slate-500 italic">{token}</span>);
    } else if (token.startsWith('"') || token.startsWith("'")) {
      nodes.push(<span key={`${keyPrefix}-t-${tokenIdx}`} className="text-emerald-300">{token}</span>);
    } else if (token.startsWith('@')) {
      nodes.push(<span key={`${keyPrefix}-t-${tokenIdx}`} className="text-cyan-300">{token}</span>);
    } else if (/^\d/.test(token)) {
      nodes.push(<span key={`${keyPrefix}-t-${tokenIdx}`} className="text-amber-300">{token}</span>);
    } else if (PY_KEYWORDS.has(token)) {
      nodes.push(<span key={`${keyPrefix}-t-${tokenIdx}`} className="text-violet-300 font-medium">{token}</span>);
    } else {
      nodes.push(token);
    }
    lastIndex = pattern.lastIndex;
    tokenIdx += 1;
  }
  if (lastIndex < line.length) nodes.push(line.slice(lastIndex));
  return nodes;
}

function highlightJsLine(line: string, keyPrefix: number): ReactNode[] {
  const nodes: ReactNode[] = [];
  const trimmedStart = line.search(/\S/);
  if (trimmedStart >= 0 && line.slice(trimmedStart, trimmedStart + 2) === '//') {
    return [<span key={`${keyPrefix}-c`} className="text-slate-500 italic">{line}</span>];
  }
  const pattern =
    /("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\/\/.*$|\b\d+(?:\.\d+)?\b|\b[A-Za-z_$][A-Za-z0-9_$]*\b)/g;

  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let tokenIdx = 0;

  while ((match = pattern.exec(line)) !== null) {
    if (match.index > lastIndex) nodes.push(line.slice(lastIndex, match.index));
    const token = match[0];
    if (token.startsWith('//')) {
      nodes.push(<span key={`${keyPrefix}-t-${tokenIdx}`} className="text-slate-500 italic">{token}</span>);
    } else if (token.startsWith('"') || token.startsWith("'") || token.startsWith('`')) {
      nodes.push(<span key={`${keyPrefix}-t-${tokenIdx}`} className="text-emerald-300">{token}</span>);
    } else if (/^\d/.test(token)) {
      nodes.push(<span key={`${keyPrefix}-t-${tokenIdx}`} className="text-amber-300">{token}</span>);
    } else if (JS_KEYWORDS.has(token)) {
      nodes.push(<span key={`${keyPrefix}-t-${tokenIdx}`} className="text-violet-300 font-medium">{token}</span>);
    } else {
      nodes.push(token);
    }
    lastIndex = pattern.lastIndex;
    tokenIdx += 1;
  }
  if (lastIndex < line.length) nodes.push(line.slice(lastIndex));
  return nodes;
}

function highlightDiffLine(line: string, keyPrefix: number): ReactNode {
  if (line.startsWith('+') && !line.startsWith('+++')) {
    return <span key={keyPrefix} className="block bg-emerald-950/60 text-emerald-300 -mx-4 px-4">{line}</span>;
  }
  if (line.startsWith('-') && !line.startsWith('---')) {
    return <span key={keyPrefix} className="block bg-rose-950/60 text-rose-300 -mx-4 px-4">{line}</span>;
  }
  if (line.startsWith('@@') || line.startsWith('diff ') || line.startsWith('---') || line.startsWith('+++')) {
    return <span key={keyPrefix} className="block text-cyan-300 font-medium">{line}</span>;
  }
  return <span key={keyPrefix}>{line}</span>;
}

export function CodeViewer({
  content,
  language = 'python',
  maxHeightClass = 'max-h-[480px]',
  highlightLine,
  highlightStartLine,
  highlightEndLine,
  scrollKey,
}: CodeViewerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const targetRowRef = useRef<HTMLTableRowElement | null>(null);
  const lines = content.replace(/\n$/, '').split('\n');

  const rangeStart = highlightStartLine ?? highlightLine;
  const rangeEnd = highlightEndLine ?? highlightStartLine ?? highlightLine;

  useEffect(() => {
    if (!rangeStart || !containerRef.current || !targetRowRef.current) return;
    const container = containerRef.current;
    const row = targetRowRef.current;
    const targetTop = Math.max(0, row.offsetTop - container.clientHeight / 3);
    container.scrollTo({top: targetTop, behavior: 'smooth'});
  }, [rangeStart, scrollKey, content]);

  return (
    <div
      ref={containerRef}
      className={`overflow-auto rounded-lg border border-slate-800 bg-[#0B101B] text-slate-200 text-[12.5px] leading-6 font-mono ${maxHeightClass}`}
    >
      <table className="w-full border-collapse">
        <tbody>
          {lines.map((line, idx) => {
            const lineNum = idx + 1;
            const isHighlighted =
              rangeStart !== undefined && rangeEnd !== undefined && lineNum >= rangeStart && lineNum <= rangeEnd;
            const isRangeStart = rangeStart === lineNum;
            const rendered =
              language === 'python'
                ? highlightPythonLine(line, idx)
                : language === 'javascript' || language === 'typescript'
                ? highlightJsLine(line, idx)
                : language === 'diff'
                ? highlightDiffLine(line, idx)
                : line;
            return (
              <tr
                key={idx}
                ref={isRangeStart ? targetRowRef : undefined}
                className={
                  isHighlighted
                    ? 'bg-blue-950/60 border-l-2 border-l-cyan-400'
                    : 'hover:bg-slate-800/30'
                }
              >
                <td className="select-none w-12 pr-3 pl-2.5 text-right align-top text-slate-500 tabular-nums border-r border-slate-800/80">
                  {lineNum}
                </td>
                <td className="px-4 whitespace-pre align-top">{rendered || ' '}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
