import crypto from 'crypto';
import fs from 'fs';
import path from 'path';
import {createRequire} from 'module';
import {Language, Parser, type Node as TSNode} from 'web-tree-sitter';
import type {ImportBinding, ParsedChunkInput, PreparsedFile} from './jsParser.ts';

const require = createRequire(import.meta.url);

export interface TreeSitterLanguageSpec {
  language: string;
  wasmFile: string;
}

const EXTENSION_MAP: Record<string, TreeSitterLanguageSpec> = {
  '.py': {language: 'python', wasmFile: 'tree-sitter-python.wasm'},
  '.js': {language: 'javascript', wasmFile: 'tree-sitter-javascript.wasm'},
  '.jsx': {language: 'javascript', wasmFile: 'tree-sitter-javascript.wasm'},
  '.mjs': {language: 'javascript', wasmFile: 'tree-sitter-javascript.wasm'},
  '.cjs': {language: 'javascript', wasmFile: 'tree-sitter-javascript.wasm'},
  '.ts': {language: 'typescript', wasmFile: 'tree-sitter-typescript.wasm'},
  '.mts': {language: 'typescript', wasmFile: 'tree-sitter-typescript.wasm'},
  '.cts': {language: 'typescript', wasmFile: 'tree-sitter-typescript.wasm'},
  '.tsx': {language: 'typescript', wasmFile: 'tree-sitter-tsx.wasm'},
  '.java': {language: 'java', wasmFile: 'tree-sitter-java.wasm'},
  '.go': {language: 'go', wasmFile: 'tree-sitter-go.wasm'},
  '.rs': {language: 'rust', wasmFile: 'tree-sitter-rust.wasm'},
  '.c': {language: 'c', wasmFile: 'tree-sitter-c.wasm'},
  '.h': {language: 'c', wasmFile: 'tree-sitter-c.wasm'},
  '.cpp': {language: 'cpp', wasmFile: 'tree-sitter-cpp.wasm'},
  '.cc': {language: 'cpp', wasmFile: 'tree-sitter-cpp.wasm'},
  '.cxx': {language: 'cpp', wasmFile: 'tree-sitter-cpp.wasm'},
  '.hpp': {language: 'cpp', wasmFile: 'tree-sitter-cpp.wasm'},
  '.hxx': {language: 'cpp', wasmFile: 'tree-sitter-cpp.wasm'},
};

export const TREE_SITTER_SUPPORTED_EXTENSIONS: Record<string, string> = Object.fromEntries(
  Object.entries(EXTENSION_MAP).map(([ext, spec]) => [ext, spec.language])
);

let initPromise: Promise<boolean> | null = null;
let runtimeReady = false;
let wasmDir = '';
const languageCache = new Map<string, Language>();
let sharedParser: Parser | null = null;

function resolveWasmDir(): string {
  try {
    const pkgPath = require.resolve('tree-sitter-wasms/package.json');
    return path.join(path.dirname(pkgPath), 'out');
  } catch {
    return path.resolve(process.cwd(), 'node_modules', 'tree-sitter-wasms', 'out');
  }
}

function sha256(text: string): string {
  return crypto.createHash('sha256').update(text, 'utf8').digest('hex');
}

function getExtLower(filePath: string): string {
  const base = filePath.split('/').pop() || '';
  const dot = base.lastIndexOf('.');
  return dot <= 0 ? '' : base.slice(dot).toLowerCase();
}

export function detectTreeSitterLanguage(filePath: string): string | null {
  return EXTENSION_MAP[getExtLower(filePath)]?.language ?? null;
}

export function isTreeSitterSupportedFile(filePath: string): boolean {
  return Boolean(EXTENSION_MAP[getExtLower(filePath)]);
}

export function isTreeSitterAvailable(): boolean {
  return runtimeReady;
}

export function getLoadedTreeSitterLanguages(): string[] {
  return Array.from(new Set(Object.values(EXTENSION_MAP).map((s) => s.language))).sort();
}

export async function initTreeSitter(): Promise<{available: boolean; languages: string[]}> {
  if (runtimeReady) {
    return {available: true, languages: getLoadedTreeSitterLanguages()};
  }
  if (!initPromise) {
    initPromise = (async () => {
      try {
        wasmDir = resolveWasmDir();
        await Parser.init();
        sharedParser = new Parser();
        runtimeReady = fs.existsSync(wasmDir);
        return runtimeReady;
      } catch {
        runtimeReady = false;
        sharedParser = null;
        return false;
      }
    })();
  }
  const ok = await initPromise;
  return {available: ok, languages: ok ? getLoadedTreeSitterLanguages() : []};
}

async function loadGrammar(spec: TreeSitterLanguageSpec): Promise<Language | null> {
  const cached = languageCache.get(spec.wasmFile);
  if (cached) return cached;
  const {available} = await initTreeSitter();
  if (!available) return null;
  const fullPath = path.join(wasmDir, spec.wasmFile);
  if (!fs.existsSync(fullPath)) return null;
  const lang = await Language.load(fullPath);
  languageCache.set(spec.wasmFile, lang);
  return lang;
}

function getNamedChildren(node: TSNode): TSNode[] {
  const result: TSNode[] = [];
  for (const ch of node.namedChildren) {
    if (ch) result.push(ch);
  }
  return result;
}

function findFirstErrorNode(root: TSNode): TSNode | null {
  const stack: TSNode[] = [root];
  while (stack.length > 0) {
    const cur = stack.pop()!;
    if (cur.isError || cur.isMissing) return cur;
    for (let i = cur.childCount - 1; i >= 0; i -= 1) {
      const ch = cur.child(i);
      if (ch && ch.hasError) stack.push(ch);
    }
  }
  return null;
}

function leadingDocComment(node: TSNode, lines: string[]): string {
  const prev = node.previousNamedSibling;
  if (prev && (prev.type === 'comment' || prev.type === 'line_comment' || prev.type === 'block_comment')) {
    const raw = prev.text
      .replace(/^\/\*\*?/, '')
      .replace(/\*\/$/, '')
      .replace(/^\/\/\/?/, '')
      .replace(/^#/, '')
      .split(/\r?\n/)
      .map((l) => l.replace(/^\s*\*\s?/, '').trim())
      .filter(Boolean)[0];
    if (raw) return raw.slice(0, 180);
  }
  // Python docstring inside function/class body
  const body = node.childForFieldName('body');
  if (body && body.namedChildCount > 0) {
    const first = body.namedChild(0);
    if (first?.type === 'expression_statement' && first.namedChild(0)?.type === 'string') {
      return first.namedChild(0)!.text.replace(/^['"]{1,3}|['"]{1,3}$/g, '').trim().split('\n')[0].slice(0, 180);
    }
  }
  void lines;
  return '';
}

function cleanCallee(text: string): string {
  const collapsed = text.replace(/\s+/g, '').replace(/\?\./g, '.').replace(/::/g, '.').replace(/->/g, '.');
  const trimmed = collapsed.replace(/<[^>]*>/g, '').replace(/^\*+/, '');
  return trimmed.length <= 120 ? trimmed : trimmed.slice(0, 120);
}

function extractCalls(node: TSNode, lang: string, skipNestedDecls = false): string[] {
  const found = new Set<string>();
  const nestedTypes = new Set([
    'function_definition',
    'class_definition',
    'function_declaration',
    'method_definition',
    'class_declaration',
    'method_declaration',
    'constructor_declaration',
    'function_item',
    'impl_item',
  ]);

  const walk = (cur: TSNode, isRoot: boolean) => {
    if (skipNestedDecls && !isRoot && nestedTypes.has(cur.type)) {
      return;
    }

    if (lang === 'python' && cur.type === 'call') {
      const fn = cur.childForFieldName('function');
      if (fn) {
        const name = cleanCallee(fn.text);
        if (name) found.add(name);
      }
    } else if (
      (lang === 'javascript' || lang === 'typescript') &&
      (cur.type === 'call_expression' || cur.type === 'new_expression')
    ) {
      const fn = cur.childForFieldName('function') || cur.childForFieldName('constructor');
      if (fn) {
        const name = cleanCallee(fn.text);
        if (name && !name.includes('(')) found.add(name);
      }
    } else if ((lang === 'javascript' || lang === 'typescript') && (cur.type === 'jsx_opening_element' || cur.type === 'jsx_self_closing_element')) {
      const tag = cur.childForFieldName('name');
      if (tag) {
        const name = cleanCallee(tag.text);
        if (name && (/^[A-Z]/.test(name) || name.includes('.'))) found.add(name);
      }
    } else if (lang === 'java' && cur.type === 'method_invocation') {
      const obj = cur.childForFieldName('object');
      const nameNode = cur.childForFieldName('name');
      if (nameNode) {
        const full = obj ? `${cleanCallee(obj.text)}.${nameNode.text}` : nameNode.text;
        if (full && !full.includes('(')) found.add(full);
      }
    } else if (lang === 'java' && cur.type === 'object_creation_expression') {
      const typeNode = cur.childForFieldName('type');
      if (typeNode) {
        const t = cleanCallee(typeNode.text);
        if (t) found.add(t);
      }
    } else if ((lang === 'go' || lang === 'rust' || lang === 'c' || lang === 'cpp') && cur.type === 'call_expression') {
      const fn = cur.childForFieldName('function');
      if (fn) {
        const name = cleanCallee(fn.text);
        if (name && !name.includes('(')) found.add(name);
      }
    } else if (lang === 'rust' && cur.type === 'macro_invocation') {
      const macro = cur.childForFieldName('macro');
      if (macro) {
        const name = cleanCallee(macro.text);
        if (name) found.add(`${name}!`);
      }
    }

    for (let i = 0; i < cur.namedChildCount; i += 1) {
      const ch = cur.namedChild(i);
      if (ch) walk(ch, false);
    }
  };

  walk(node, true);
  return Array.from(found).sort();
}

function extractImports(
  root: TSNode,
  lang: string
): {imports: string[]; importedModules: string[]; importBindings: ImportBinding[]} {
  const imports: string[] = [];
  const modules = new Set<string>();
  const bindings: ImportBinding[] = [];

  const stripQuotes = (s: string) => s.replace(/^['"`<]|['"`>]$/g, '').trim();

  if (lang === 'python') {
    for (let i = 0; i < root.namedChildCount; i += 1) {
      const stmt = root.namedChild(i)!;
      if (stmt.type === 'import_statement') {
        const text = stmt.text.trim();
        imports.push(text);
        for (let j = 0; j < stmt.namedChildCount; j += 1) {
          const item = stmt.namedChild(j)!;
          if (item.type === 'dotted_name') {
            const mod = item.text.trim();
            modules.add(mod);
            bindings.push({
              local_name: mod.split('.')[0],
              module: mod,
              imported_name: null,
              level: 0,
              is_wildcard: false,
              is_default: false,
              is_require: false,
            });
          } else if (item.type === 'aliased_import') {
            const mod = item.childForFieldName('name')?.text.trim() || '';
            const alias = item.childForFieldName('alias')?.text.trim() || mod;
            if (mod) {
              modules.add(mod);
              bindings.push({
                local_name: alias,
                module: mod,
                imported_name: null,
                level: 0,
                is_wildcard: false,
                is_default: false,
                is_require: false,
              });
            }
          }
        }
      } else if (stmt.type === 'import_from_statement') {
        const text = stmt.text.trim();
        imports.push(text);
        const modNode = stmt.childForFieldName('module_name');
        let rawMod = modNode ? modNode.text.trim() : '';
        let level = 0;
        while (rawMod.startsWith('.')) {
          level += 1;
          rawMod = rawMod.slice(1);
        }
        if (rawMod || level > 0) {
          modules.add('.'.repeat(level) + rawMod);
        }
        let isWildcard = false;
        for (let j = 0; j < stmt.namedChildCount; j += 1) {
          const ch = stmt.namedChild(j)!;
          if (ch.type === 'wildcard_import') {
            isWildcard = true;
            bindings.push({
              local_name: '*',
              module: rawMod,
              imported_name: null,
              level,
              is_wildcard: true,
              is_default: false,
              is_require: false,
            });
          } else if (ch !== modNode && ch.type === 'dotted_name') {
            const nm = ch.text.trim();
            bindings.push({
              local_name: nm,
              module: rawMod,
              imported_name: nm,
              level,
              is_wildcard: false,
              is_default: false,
              is_require: false,
            });
          } else if (ch.type === 'aliased_import') {
            const orig = ch.childForFieldName('name')?.text.trim() || '';
            const alias = ch.childForFieldName('alias')?.text.trim() || orig;
            if (orig) {
              bindings.push({
                local_name: alias,
                module: rawMod,
                imported_name: orig,
                level,
                is_wildcard: false,
                is_default: false,
                is_require: false,
              });
            }
          }
        }
        void isWildcard;
      }
    }
  } else if (lang === 'javascript' || lang === 'typescript') {
    for (let i = 0; i < root.namedChildCount; i += 1) {
      const stmt = root.namedChild(i)!;
      if (stmt.type === 'import_statement') {
        imports.push(stmt.text.trim());
        const srcNode = stmt.childForFieldName('source');
        const mod = srcNode ? stripQuotes(srcNode.text) : '';
        if (!mod) continue;
        modules.add(mod);
        const clause = getNamedChildren(stmt).find((c) => c.type === 'import_clause');
        if (!clause) continue;
        for (const ch of getNamedChildren(clause)) {
          if (ch.type === 'identifier') {
            bindings.push({
              local_name: ch.text.trim(),
              module: mod,
              imported_name: 'default',
              level: 0,
              is_wildcard: false,
              is_default: true,
              is_require: false,
            });
          } else if (ch.type === 'namespace_import') {
            const id = getNamedChildren(ch).find((n) => n.type === 'identifier');
            if (id) {
              bindings.push({
                local_name: id.text.trim(),
                module: mod,
                imported_name: null,
                level: 0,
                is_wildcard: true,
                is_default: false,
                is_require: false,
              });
            }
          } else if (ch.type === 'named_imports') {
            for (const sp of getNamedChildren(ch)) {
              if (sp.type === 'import_specifier') {
                const orig = sp.childForFieldName('name')?.text.trim() || '';
                const alias = sp.childForFieldName('alias')?.text.trim() || orig;
                if (alias) {
                  bindings.push({
                    local_name: alias,
                    module: mod,
                    imported_name: orig || alias,
                    level: 0,
                    is_wildcard: false,
                    is_default: false,
                    is_require: false,
                  });
                }
              }
            }
          }
        }
      } else if (stmt.type === 'export_statement') {
        const srcNode = stmt.childForFieldName('source');
        if (srcNode) {
          const mod = stripQuotes(srcNode.text);
          if (mod) {
            imports.push(stmt.text.trim().slice(0, 160));
            modules.add(mod);
          }
        }
      } else if (stmt.type === 'lexical_declaration' || stmt.type === 'variable_declaration') {
        // CommonJS require(...) support
        for (const decl of getNamedChildren(stmt)) {
          if (decl.type !== 'variable_declarator') continue;
          const val = decl.childForFieldName('value');
          if (!val || val.type !== 'call_expression') continue;
          const fn = val.childForFieldName('function');
          if (!fn || fn.text !== 'require') continue;
          const args = val.childForFieldName('arguments');
          const first = args?.namedChild(0);
          if (!first || first.type !== 'string') continue;
          const mod = stripQuotes(first.text);
          if (!mod) continue;
          modules.add(mod);
          imports.push(`require('${mod}')`);
          const nameNode = decl.childForFieldName('name');
          if (nameNode?.type === 'identifier') {
            bindings.push({
              local_name: nameNode.text.trim(),
              module: mod,
              imported_name: null,
              level: 0,
              is_wildcard: false,
              is_default: true,
              is_require: true,
            });
          } else if (nameNode?.type === 'object_pattern') {
            for (const prop of getNamedChildren(nameNode)) {
              const txt = prop.text.trim();
              if (!txt) continue;
              const [orig, alias] = txt.includes(':') ? txt.split(':').map((s) => s.trim()) : [txt, txt];
              bindings.push({
                local_name: alias,
                module: mod,
                imported_name: orig,
                level: 0,
                is_wildcard: false,
                is_default: false,
                is_require: true,
              });
            }
          }
        }
      }
    }
  } else if (lang === 'java') {
    for (let i = 0; i < root.namedChildCount; i += 1) {
      const stmt = root.namedChild(i)!;
      if (stmt.type === 'import_declaration') {
        const text = stmt.text.trim();
        imports.push(text);
        const cleaned = text.replace(/^import\s+(?:static\s+)?/, '').replace(/;$/, '').trim();
        const isWild = cleaned.endsWith('.*');
        const mod = isWild ? cleaned.slice(0, -2) : cleaned;
        modules.add(mod);
        const short = isWild ? '*' : mod.split('.').pop() || mod;
        bindings.push({
          local_name: short,
          module: mod,
          imported_name: isWild ? null : short,
          level: 0,
          is_wildcard: isWild,
          is_default: false,
          is_require: false,
        });
      }
    }
  } else if (lang === 'go') {
    for (let i = 0; i < root.namedChildCount; i += 1) {
      const stmt = root.namedChild(i)!;
      if (stmt.type !== 'import_declaration') continue;
      imports.push(stmt.text.trim().slice(0, 200));
      const specs: TSNode[] = [];
      const stack: TSNode[] = [stmt];
      while (stack.length) {
        const cur = stack.pop()!;
        if (cur.type === 'import_spec') specs.push(cur);
        else {
          for (const ch of getNamedChildren(cur)) stack.push(ch);
        }
      }
      for (const sp of specs) {
        const pNode = sp.childForFieldName('path');
        const aliasNode = sp.childForFieldName('name');
        if (!pNode) continue;
        const mod = stripQuotes(pNode.text);
        modules.add(mod);
        const local = aliasNode ? aliasNode.text.trim() : mod.split('/').pop() || mod;
        bindings.push({
          local_name: local,
          module: mod,
          imported_name: null,
          level: 0,
          is_wildcard: false,
          is_default: false,
          is_require: false,
        });
      }
    }
  } else if (lang === 'rust') {
    for (let i = 0; i < root.namedChildCount; i += 1) {
      const stmt = root.namedChild(i)!;
      if (stmt.type !== 'use_declaration') continue;
      const text = stmt.text.trim();
      imports.push(text);
      const cleaned = text.replace(/^pub\s+/, '').replace(/^use\s+/, '').replace(/;$/, '').trim();
      if (cleaned) {
        modules.add(cleaned);
        const leaf = cleaned.split('::').pop()?.replace(/[{}]/g, '').trim() || cleaned;
        bindings.push({
          local_name: leaf,
          module: cleaned,
          imported_name: leaf === '*' ? null : leaf,
          level: 0,
          is_wildcard: leaf === '*',
          is_default: false,
          is_require: false,
        });
      }
    }
  } else if (lang === 'c' || lang === 'cpp') {
    for (let i = 0; i < root.namedChildCount; i += 1) {
      const stmt = root.namedChild(i)!;
      if (stmt.type === 'preproc_include') {
        const pathNode = stmt.childForFieldName('path');
        const text = stmt.text.trim();
        imports.push(text);
        if (pathNode) {
          const mod = stripQuotes(pathNode.text);
          if (mod) {
            modules.add(mod);
            bindings.push({
              local_name: mod,
              module: mod,
              imported_name: null,
              level: 0,
              is_wildcard: false,
              is_default: false,
              is_require: false,
            });
          }
        }
      }
    }
  }

  return {
    imports,
    importedModules: Array.from(modules).sort(),
    importBindings: bindings,
  };
}

function makeChunk(
  node: TSNode,
  filePath: string,
  language: string,
  symbolName: string,
  symbolType: string,
  commitSha: string,
  lines: string[],
  imports: string[],
  calls: string[],
  exported = false
): ParsedChunkInput {
  const startLine = Math.max(1, node.startPosition.row + 1);
  const endLine = Math.max(startLine, Math.min(Math.max(1, lines.length), node.endPosition.row + 1));
  const snippet = lines.slice(startLine - 1, endLine).join('\n');
  const sig = (lines[startLine - 1] || '').trim().slice(0, 180);
  return {
    chunk_id: `${filePath}::${symbolName}::${startLine}`,
    file_path: filePath,
    language,
    symbol_name: symbolName,
    symbol_type: symbolType,
    start_line: startLine,
    end_line: endLine,
    commit_sha: commitSha,
    signature: sig,
    docstring: leadingDocComment(node, lines),
    imports,
    calls,
    params: {},
    code: snippet,
    parser_backend: `tree-sitter:${language}`,
    exported,
  };
}

function extractSymbols(
  root: TSNode,
  filePath: string,
  language: string,
  commitSha: string,
  lines: string[],
  imports: string[]
): ParsedChunkInput[] {
  const chunks: ParsedChunkInput[] = [];

  if (language === 'python') {
    const visit = (node: TSNode, classPrefix: string | null) => {
      let actual = node;
      if (node.type === 'decorated_definition') {
        const inner = getNamedChildren(node).find(
          (c) => c.type === 'function_definition' || c.type === 'class_definition'
        );
        if (inner) actual = inner;
      }
      if (actual.type === 'class_definition') {
        const name = actual.childForFieldName('name')?.text.trim() || 'AnonymousClass';
        chunks.push(makeChunk(node, filePath, language, name, 'class', commitSha, lines, imports, extractCalls(node, language, true)));
        const body = actual.childForFieldName('body');
        if (body) {
          for (const ch of getNamedChildren(body)) visit(ch, name);
        }
        return;
      }
      if (actual.type === 'function_definition') {
        const name = actual.childForFieldName('name')?.text.trim() || 'anonymous_fn';
        const isAsync = actual.text.trimStart().startsWith('async ');
        const qualified = classPrefix ? `${classPrefix}.${name}` : name;
        const symType = classPrefix ? 'method' : isAsync ? 'async_function' : 'function';
        chunks.push(makeChunk(node, filePath, language, qualified, symType, commitSha, lines, imports, extractCalls(node, language, false)));
        return;
      }
    };
    for (const top of getNamedChildren(root)) visit(top, null);
  } else if (language === 'javascript' || language === 'typescript') {
    const visit = (node: TSNode, isExported: boolean) => {
      if (node.type === 'export_statement') {
        const decl = node.childForFieldName('declaration');
        if (decl) visit(decl, true);
        return;
      }
      if (node.type === 'function_declaration' || node.type === 'generator_function_declaration') {
        const name = node.childForFieldName('name')?.text.trim();
        if (name) {
          const isAsync = node.text.trimStart().startsWith('async ');
          chunks.push(makeChunk(node, filePath, language, name, isAsync ? 'async_function' : 'function', commitSha, lines, imports, extractCalls(node, language), isExported));
        }
        return;
      }
      if (node.type === 'class_declaration') {
        const clsName = node.childForFieldName('name')?.text.trim() || 'AnonymousClass';
        chunks.push(makeChunk(node, filePath, language, clsName, 'class', commitSha, lines, imports, extractCalls(node, language, true), isExported));
        const body = node.childForFieldName('body');
        if (body) {
          for (const m of getNamedChildren(body)) {
            if (m.type === 'method_definition') {
              const mName = m.childForFieldName('name')?.text.trim();
              if (mName) {
                chunks.push(makeChunk(m, filePath, language, `${clsName}.${mName}`, 'method', commitSha, lines, imports, extractCalls(m, language)));
              }
            } else if (m.type === 'public_field_definition' || m.type === 'field_definition') {
              const val = m.childForFieldName('value');
              const mName = m.childForFieldName('name')?.text.trim();
              if (mName && val && (val.type === 'arrow_function' || val.type === 'function_expression')) {
                chunks.push(makeChunk(m, filePath, language, `${clsName}.${mName}`, 'method', commitSha, lines, imports, extractCalls(val, language)));
              }
            }
          }
        }
        return;
      }
      if (node.type === 'interface_declaration') {
        const name = node.childForFieldName('name')?.text.trim();
        if (name) {
          chunks.push(makeChunk(node, filePath, language, name, 'interface', commitSha, lines, imports, [], isExported));
        }
        return;
      }
      if (node.type === 'lexical_declaration' || node.type === 'variable_declaration') {
        for (const decl of getNamedChildren(node)) {
          if (decl.type !== 'variable_declarator') continue;
          const id = decl.childForFieldName('name');
          const val = decl.childForFieldName('value');
          if (!id || id.type !== 'identifier' || !val) continue;
          const name = id.text.trim();
          if (val.type === 'arrow_function' || val.type === 'function_expression') {
            const isAsync = val.text.trimStart().startsWith('async ');
            chunks.push(makeChunk(decl, filePath, language, name, isAsync ? 'async_function' : 'function', commitSha, lines, imports, extractCalls(val, language), isExported));
          } else if (val.type === 'class') {
            chunks.push(makeChunk(decl, filePath, language, name, 'class', commitSha, lines, imports, extractCalls(val, language, true), isExported));
          }
        }
      }
    };
    for (const top of getNamedChildren(root)) visit(top, false);
  } else if (language === 'java') {
    const visit = (node: TSNode, classPrefix: string | null) => {
      if (
        node.type === 'class_declaration' ||
        node.type === 'interface_declaration' ||
        node.type === 'enum_declaration' ||
        node.type === 'record_declaration'
      ) {
        const name = node.childForFieldName('name')?.text.trim() || 'AnonymousType';
        const full = classPrefix ? `${classPrefix}.${name}` : name;
        const symType =
          node.type === 'interface_declaration'
            ? 'interface'
            : node.type === 'enum_declaration'
            ? 'enum'
            : 'class';
        chunks.push(makeChunk(node, filePath, language, full, symType, commitSha, lines, imports, extractCalls(node, language, true), true));
        const body = node.childForFieldName('body');
        if (body) {
          for (const ch of getNamedChildren(body)) visit(ch, full);
        }
        return;
      }
      if (node.type === 'method_declaration' || node.type === 'constructor_declaration') {
        const name = node.childForFieldName('name')?.text.trim() || 'method';
        const qualified = classPrefix ? `${classPrefix}.${name}` : name;
        chunks.push(makeChunk(node, filePath, language, qualified, 'method', commitSha, lines, imports, extractCalls(node, language), false));
      }
    };
    for (const top of getNamedChildren(root)) visit(top, null);
  } else if (language === 'go') {
    for (const top of getNamedChildren(root)) {
      if (top.type === 'function_declaration') {
        const name = top.childForFieldName('name')?.text.trim();
        if (name) {
          chunks.push(makeChunk(top, filePath, language, name, 'function', commitSha, lines, imports, extractCalls(top, language), /^[A-Z]/.test(name)));
        }
      } else if (top.type === 'method_declaration') {
        const name = top.childForFieldName('name')?.text.trim() || 'method';
        const recv = top.childForFieldName('receiver')?.text.replace(/[()*]/g, '').trim().split(/\s+/).pop() || '';
        const qualified = recv ? `${recv}.${name}` : name;
        chunks.push(makeChunk(top, filePath, language, qualified, 'method', commitSha, lines, imports, extractCalls(top, language), /^[A-Z]/.test(name)));
      } else if (top.type === 'type_declaration') {
        for (const spec of getNamedChildren(top)) {
          if (spec.type !== 'type_spec') continue;
          const name = spec.childForFieldName('name')?.text.trim();
          const tNode = spec.childForFieldName('type');
          if (!name) continue;
          const symType = tNode?.type === 'interface_type' ? 'interface' : 'struct';
          chunks.push(makeChunk(spec, filePath, language, name, symType, commitSha, lines, imports, [], /^[A-Z]/.test(name)));
        }
      }
    }
  } else if (language === 'rust') {
    const visit = (node: TSNode, prefix: string | null) => {
      if (node.type === 'function_item') {
        const name = node.childForFieldName('name')?.text.trim() || 'fn';
        const qualified = prefix ? `${prefix}.${name}` : name;
        const symType = prefix ? 'method' : 'function';
        chunks.push(makeChunk(node, filePath, language, qualified, symType, commitSha, lines, imports, extractCalls(node, language), node.text.trimStart().startsWith('pub ')));
      } else if (node.type === 'struct_item' || node.type === 'enum_item' || node.type === 'trait_item') {
        const name = node.childForFieldName('name')?.text.trim();
        if (name) {
          const symType = node.type === 'struct_item' ? 'struct' : node.type === 'enum_item' ? 'enum' : 'interface';
          chunks.push(makeChunk(node, filePath, language, name, symType, commitSha, lines, imports, [], node.text.trimStart().startsWith('pub ')));
        }
      } else if (node.type === 'impl_item') {
        const tNode = node.childForFieldName('type');
        const implName = tNode ? cleanCallee(tNode.text) : '';
        const body = node.childForFieldName('body');
        if (body) {
          for (const ch of getNamedChildren(body)) visit(ch, implName || prefix);
        }
      }
    };
    for (const top of getNamedChildren(root)) visit(top, null);
  } else if (language === 'c' || language === 'cpp') {
    const extractFnName = (decl: TSNode | null): string => {
      if (!decl) return '';
      if (decl.type === 'identifier' || decl.type === 'field_identifier' || decl.type === 'qualified_identifier') {
        return cleanCallee(decl.text);
      }
      const inner = decl.childForFieldName('declarator');
      if (inner) return extractFnName(inner);
      return '';
    };
    const visit = (node: TSNode, prefix: string | null) => {
      if (node.type === 'function_definition') {
        const name = extractFnName(node.childForFieldName('declarator')) || 'fn';
        const qualified = prefix && !name.includes('.') ? `${prefix}.${name}` : name;
        const symType = prefix || name.includes('.') ? 'method' : 'function';
        chunks.push(makeChunk(node, filePath, language, qualified, symType, commitSha, lines, imports, extractCalls(node, language)));
      } else if (node.type === 'class_specifier' || node.type === 'struct_specifier') {
        const name = node.childForFieldName('name')?.text.trim();
        if (name) {
          const symType = node.type === 'class_specifier' ? 'class' : 'struct';
          chunks.push(makeChunk(node, filePath, language, name, symType, commitSha, lines, imports, []));
          const body = node.childForFieldName('body');
          if (body) {
            for (const ch of getNamedChildren(body)) visit(ch, name);
          }
        }
      } else if (node.type === 'namespace_definition') {
        const body = node.childForFieldName('body');
        if (body) {
          for (const ch of getNamedChildren(body)) visit(ch, prefix);
        }
      }
    };
    for (const top of getNamedChildren(root)) visit(top, null);
  }

  return chunks;
}

export async function parseWithTreeSitter(
  filePath: string,
  source: string,
  commitSha: string
): Promise<PreparsedFile> {
  const ext = getExtLower(filePath);
  const spec = EXTENSION_MAP[ext];
  const lines = source.split(/\r?\n/);
  const lineCount = source.length === 0 ? 0 : lines.length;
  const hash = sha256(source);

  if (!spec) {
    return {
      file_path: filePath,
      language: 'text',
      sha256: hash,
      line_count: lineCount,
      imports: [],
      imported_modules: [],
      import_bindings: [],
      chunks: [],
      parse_error: `Unsupported language extension: ${ext || '(none)'}`,
      parser_backend: 'none',
    };
  }

  const grammar = await loadGrammar(spec);
  if (!grammar || !sharedParser) {
    throw new Error(`Tree-sitter WASM grammar unavailable for ${spec.language} (${spec.wasmFile})`);
  }

  sharedParser.setLanguage(grammar);
  const tree = sharedParser.parse(source);
  if (!tree) {
    return {
      file_path: filePath,
      language: spec.language,
      sha256: hash,
      line_count: lineCount,
      imports: [],
      imported_modules: [],
      import_bindings: [],
      chunks: [],
      parse_error: `Tree-sitter returned null syntax tree for ${filePath}`,
      parser_backend: `tree-sitter:${spec.language}`,
    };
  }

  try {
    const root = tree.rootNode;
    let parseError: string | null = null;
    if (root.hasError) {
      const errNode = findFirstErrorNode(root);
      if (errNode) {
        parseError = `Syntax error near line ${errNode.startPosition.row + 1}, col ${errNode.startPosition.column + 1}`;
      } else {
        parseError = 'Syntax error detected in parse tree';
      }
    }

    const {imports, importedModules, importBindings} = extractImports(root, spec.language);
    const chunks = extractSymbols(root, filePath, spec.language, commitSha, lines, imports);

    if (chunks.length === 0 && source.trim().length > 0 && !parseError) {
      chunks.push(
        makeChunk(root, filePath, spec.language, '<module>', 'module', commitSha, lines, imports, extractCalls(root, spec.language))
      );
    }

    return {
      file_path: filePath,
      language: spec.language,
      sha256: hash,
      line_count: lineCount,
      imports,
      imported_modules: importedModules,
      import_bindings: importBindings,
      chunks,
      parse_error: parseError,
      parser_backend: `tree-sitter:${spec.language}`,
    };
  } finally {
    tree.delete();
  }
}
