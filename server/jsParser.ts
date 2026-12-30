import {parse, type ParserPlugin} from '@babel/parser';
import crypto from 'crypto';

export interface ImportBinding {
  local_name: string;
  module: string;
  imported_name: string | null;
  level: number;
  is_wildcard: boolean;
  is_default: boolean;
  is_require: boolean;
}

export interface ParsedChunkInput {
  chunk_id: string;
  file_path: string;
  language: string;
  symbol_name: string;
  symbol_type: string;
  start_line: number;
  end_line: number;
  commit_sha: string;
  signature: string;
  docstring: string;
  imports: string[];
  calls: string[];
  params: Record<string, unknown>;
  code: string;
  parser_backend: string;
  exported?: boolean;
}

export interface PreparsedFile {
  file_path: string;
  language: string;
  sha256: string;
  line_count: number;
  imports: string[];
  imported_modules: string[];
  import_bindings: ImportBinding[];
  chunks: ParsedChunkInput[];
  parse_error: string | null;
  parser_backend: string;
}

interface AnyNode {
  type: string;
  loc?: {start: {line: number; column: number}; end: {line: number; column: number}} | null;
  leadingComments?: Array<{value: string}>;
  [key: string]: unknown;
}

function isAstNode(v: unknown): v is AnyNode {
  return Boolean(v && typeof v === 'object' && typeof (v as AnyNode).type === 'string');
}

function sha256(text: string): string {
  return crypto.createHash('sha256').update(text, 'utf8').digest('hex');
}

function memberToName(node: AnyNode | null | undefined): string {
  if (!node) return '';
  if (node.type === 'Identifier') return String(node.name || '');
  if (node.type === 'ThisExpression') return 'this';
  if (node.type === 'Super') return 'super';
  if (node.type === 'JSXIdentifier') return String(node.name || '');
  if (node.type === 'JSXMemberExpression') {
    const obj = memberToName(node.object as AnyNode);
    const prop = memberToName(node.property as AnyNode);
    return obj && prop ? `${obj}.${prop}` : prop || obj;
  }
  if (node.type === 'MemberExpression' || node.type === 'OptionalMemberExpression') {
    const obj = memberToName(node.object as AnyNode);
    const computed = Boolean(node.computed);
    if (computed) return obj;
    const prop = memberToName(node.property as AnyNode);
    return obj && prop ? `${obj}.${prop}` : prop || obj;
  }
  return '';
}

function collectCallsInNode(root: AnyNode, skipNestedBodies = false): string[] {
  const found = new Set<string>();
  const walk = (node: unknown, isRoot: boolean) => {
    if (!isAstNode(node)) return;
    if (
      skipNestedBodies &&
      !isRoot &&
      (node.type === 'ClassMethod' ||
        node.type === 'ClassPrivateMethod' ||
        node.type === 'FunctionDeclaration')
    ) {
      return;
    }
    if (node.type === 'CallExpression' || node.type === 'OptionalCallExpression' || node.type === 'NewExpression') {
      const callee = memberToName(node.callee as AnyNode);
      if (callee && !callee.includes(' ')) {
        found.add(callee);
      }
    } else if (node.type === 'JSXOpeningElement') {
      const tagName = memberToName(node.name as AnyNode);
      // Only record custom component renders (Capitalized or member expression), not native HTML tags
      if (tagName && (/^[A-Z]/.test(tagName) || tagName.includes('.'))) {
        found.add(tagName);
      }
    }
    for (const [key, val] of Object.entries(node)) {
      if (key === 'loc' || key === 'leadingComments' || key === 'trailingComments' || key === 'innerComments') {
        continue;
      }
      if (Array.isArray(val)) {
        for (const item of val) {
          if (isAstNode(item)) walk(item, false);
        }
      } else if (isAstNode(val)) {
        walk(val, false);
      }
    }
  };
  walk(root, true);
  return Array.from(found).sort();
}

function extractParamsMeta(fnNode: AnyNode): Record<string, unknown> {
  const params = Array.isArray(fnNode.params) ? fnNode.params : [];
  const names: string[] = [];
  let required = 0;
  let hasVararg = false;
  for (const raw of params) {
    if (!isAstNode(raw)) continue;
    if (raw.type === 'Identifier') {
      names.push(String(raw.name));
      required += 1;
    } else if (raw.type === 'AssignmentPattern') {
      if (isAstNode(raw.left) && raw.left.type === 'Identifier') names.push(String(raw.left.name));
      else names.push('arg');
    } else if (raw.type === 'RestElement') {
      hasVararg = true;
      if (isAstNode(raw.argument) && raw.argument.type === 'Identifier') {
        names.push(`...${String(raw.argument.name)}`);
      }
    } else {
      names.push('destructured');
      required += 1;
    }
  }
  return {
    total_positional: params.length,
    required_positional: required,
    has_vararg: hasVararg,
    has_kwarg: false,
    param_names: names,
    required_kwonly: [],
  };
}

function extractDocstring(node: AnyNode): string {
  const comments = node.leadingComments;
  if (!Array.isArray(comments) || comments.length === 0) return '';
  const last = comments[comments.length - 1]?.value || '';
  const cleaned = last
    .replace(/^\*/, '')
    .split('\n')
    .map((l) => l.replace(/^\s*\*\s?/, '').trim())
    .filter(Boolean)[0];
  return (cleaned || '').slice(0, 180);
}

export function isJsTsFile(filePath: string): boolean {
  return /\.(jsx?|mjs|cjs|tsx?|mts|cts)$/i.test(filePath);
}

function detectJsTsLanguage(filePath: string): string {
  return /\.(tsx?|mts|cts)$/i.test(filePath) ? 'typescript' : 'javascript';
}

export function parseJsTsSource(filePath: string, source: string, commitSha: string): PreparsedFile {
  const language = detectJsTsLanguage(filePath);
  const lines = source.split(/\r?\n/);
  const lineCount = source.length === 0 ? 0 : lines.length;
  const hash = sha256(source);
  const isTs = language === 'typescript';
  const isJsx = /\.(jsx|tsx|js|mjs)$/i.test(filePath);

  const plugins: ParserPlugin[] = [
    ...(isTs ? (['typescript'] as ParserPlugin[]) : []),
    ...(isJsx && !(isTs && !filePath.endsWith('.tsx')) ? (['jsx'] as ParserPlugin[]) : []),
    'decorators-legacy',
    'exportDefaultFrom',
  ];

  let ast: AnyNode | null = null;
  let lastErr: Error | null = null;
  for (const sourceType of ['module', 'script'] as const) {
    try {
      ast = parse(source, {
        sourceType,
        plugins,
        allowReturnOutsideFunction: true,
        allowAwaitOutsideFunction: true,
        errorRecovery: false,
      }) as unknown as AnyNode;
      break;
    } catch (err) {
      lastErr = err instanceof Error ? err : new Error(String(err));
    }
  }

  if (!ast) {
    return {
      file_path: filePath,
      language,
      sha256: hash,
      line_count: lineCount,
      imports: [],
      imported_modules: [],
      import_bindings: [],
      chunks: [],
      parse_error: lastErr ? lastErr.message : 'Failed to parse JavaScript/TypeScript AST',
      parser_backend: '@babel/parser',
    };
  }

  const program = ast.program as AnyNode;
  const body = Array.isArray(program?.body) ? (program.body as AnyNode[]) : [];
  const imports: string[] = [];
  const importedModules = new Set<string>();
  const importBindings: ImportBinding[] = [];
  const exportedNames = new Set<string>();
  const chunks: ParsedChunkInput[] = [];

  const registerRequireBinding = (decl: AnyNode) => {
    const init = decl.init as AnyNode | undefined;
    if (!init || init.type !== 'CallExpression') return;
    if (!isAstNode(init.callee) || init.callee.type !== 'Identifier' || init.callee.name !== 'require') return;
    const args = Array.isArray(init.arguments) ? init.arguments : [];
    const first = args[0] as AnyNode | undefined;
    if (!first || first.type !== 'StringLiteral') return;
    const mod = String(first.value);
    importedModules.add(mod);
    imports.push(`require('${mod}')`);
    const id = decl.id as AnyNode | undefined;
    if (!id) return;
    if (id.type === 'Identifier') {
      importBindings.push({
        local_name: String(id.name),
        module: mod,
        imported_name: null,
        level: 0,
        is_wildcard: false,
        is_default: true,
        is_require: true,
      });
    } else if (id.type === 'ObjectPattern' && Array.isArray(id.properties)) {
      for (const prop of id.properties) {
        if (isAstNode(prop) && prop.type === 'ObjectProperty') {
          const importedName = memberToName(prop.key as AnyNode);
          const localName = memberToName(prop.value as AnyNode) || importedName;
          if (localName) {
            importBindings.push({
              local_name: localName,
              module: mod,
              imported_name: importedName || null,
              level: 0,
              is_wildcard: false,
              is_default: false,
              is_require: true,
            });
          }
        }
      }
    }
  };

  // First pass: collect imports, requires, and export names
  for (const stmt of body) {
    if (stmt.type === 'ImportDeclaration') {
      const mod = String((stmt.source as AnyNode)?.value || '');
      if (!mod) continue;
      importedModules.add(mod);
      const specs = Array.isArray(stmt.specifiers) ? (stmt.specifiers as AnyNode[]) : [];
      if (specs.length === 0) {
        imports.push(`import '${mod}'`);
      } else {
        const names: string[] = [];
        for (const sp of specs) {
          const local = String((sp.local as AnyNode)?.name || '');
          if (sp.type === 'ImportDefaultSpecifier') {
            names.push(local);
            importBindings.push({
              local_name: local,
              module: mod,
              imported_name: 'default',
              level: 0,
              is_wildcard: false,
              is_default: true,
              is_require: false,
            });
          } else if (sp.type === 'ImportNamespaceSpecifier') {
            names.push(`* as ${local}`);
            importBindings.push({
              local_name: local,
              module: mod,
              imported_name: null,
              level: 0,
              is_wildcard: true,
              is_default: false,
              is_require: false,
            });
          } else if (sp.type === 'ImportSpecifier') {
            const imported = memberToName(sp.imported as AnyNode);
            names.push(imported && imported !== local ? `${imported} as ${local}` : local);
            importBindings.push({
              local_name: local,
              module: mod,
              imported_name: imported || local,
              level: 0,
              is_wildcard: false,
              is_default: false,
              is_require: false,
            });
          }
        }
        imports.push(`import ${names.join(', ')} from '${mod}'`);
      }
    } else if (stmt.type === 'ExportNamedDeclaration' && stmt.source) {
      const mod = String((stmt.source as AnyNode)?.value || '');
      if (mod) {
        importedModules.add(mod);
        imports.push(`export ... from '${mod}'`);
      }
    } else if (stmt.type === 'ExportAllDeclaration' && stmt.source) {
      const mod = String((stmt.source as AnyNode)?.value || '');
      if (mod) {
        importedModules.add(mod);
        imports.push(`export * from '${mod}'`);
      }
    } else if (stmt.type === 'ExportDefaultDeclaration') {
      const decl = stmt.declaration as AnyNode;
      if (decl?.type === 'Identifier') exportedNames.add(String(decl.name));
    } else if (stmt.type === 'ExportNamedDeclaration' && Array.isArray(stmt.specifiers)) {
      for (const sp of stmt.specifiers as AnyNode[]) {
        if (sp.type === 'ExportSpecifier' && isAstNode(sp.local)) {
          exportedNames.add(String(sp.local.name));
        }
      }
    } else if (stmt.type === 'VariableDeclaration' && Array.isArray(stmt.declarations)) {
      for (const d of stmt.declarations as AnyNode[]) {
        registerRequireBinding(d);
      }
    }
  }

  const makeChunk = (
    node: AnyNode,
    name: string,
    symType: string,
    isExported: boolean,
    fnNodeForParams?: AnyNode,
    skipNested = false
  ): ParsedChunkInput => {
    const startLine = Math.max(1, node.loc?.start.line || 1);
    const endLine = Math.max(startLine, Math.min(Math.max(1, lineCount), node.loc?.end.line || startLine));
    const snippet = lines.slice(startLine - 1, endLine).join('\n');
    const sig = (lines[startLine - 1] || '').trim().slice(0, 180);
    return {
      chunk_id: `${filePath}::${name}::${startLine}`,
      file_path: filePath,
      language,
      symbol_name: name,
      symbol_type: symType,
      start_line: startLine,
      end_line: endLine,
      commit_sha: commitSha,
      signature: sig,
      docstring: extractDocstring(node),
      imports,
      calls: collectCallsInNode(node, skipNested),
      params: fnNodeForParams ? extractParamsMeta(fnNodeForParams) : {},
      code: snippet,
      parser_backend: '@babel/parser',
      exported: isExported || exportedNames.has(name),
    };
  };

  const processDecl = (stmt: AnyNode, isExported: boolean) => {
    if (stmt.type === 'FunctionDeclaration' && isAstNode(stmt.id)) {
      const name = String(stmt.id.name);
      const isAsync = Boolean(stmt.async);
      chunks.push(makeChunk(stmt, name, isAsync ? 'async_function' : 'function', isExported, stmt));
    } else if (stmt.type === 'ClassDeclaration' && isAstNode(stmt.id)) {
      const className = String(stmt.id.name);
      chunks.push(makeChunk(stmt, className, 'class', isExported, undefined, true));
      const classBody = (stmt.body as AnyNode)?.body;
      if (Array.isArray(classBody)) {
        for (const member of classBody as AnyNode[]) {
          if (member.type === 'ClassMethod' || member.type === 'ClassPrivateMethod') {
            const mName = memberToName(member.key as AnyNode);
            if (mName) {
              chunks.push(makeChunk(member, `${className}.${mName}`, 'method', false, member));
            }
          } else if (
            member.type === 'ClassProperty' &&
            isAstNode(member.value) &&
            (member.value.type === 'ArrowFunctionExpression' || member.value.type === 'FunctionExpression')
          ) {
            const mName = memberToName(member.key as AnyNode);
            if (mName) {
              chunks.push(makeChunk(member, `${className}.${mName}`, 'method', false, member.value));
            }
          }
        }
      }
    } else if (stmt.type === 'VariableDeclaration' && Array.isArray(stmt.declarations)) {
      for (const decl of stmt.declarations as AnyNode[]) {
        const init = decl.init as AnyNode | undefined;
        if (!init || !isAstNode(decl.id) || decl.id.type !== 'Identifier') continue;
        const name = String(decl.id.name);
        if (init.type === 'ArrowFunctionExpression' || init.type === 'FunctionExpression') {
          const isAsync = Boolean(init.async);
          chunks.push(makeChunk(decl, name, isAsync ? 'async_function' : 'function', isExported, init));
        } else if (init.type === 'ClassExpression') {
          chunks.push(makeChunk(decl, name, 'class', isExported, undefined, true));
        } else if (
          init.type === 'CallExpression' &&
          Array.isArray(init.arguments) &&
          init.arguments.some(
            (a) =>
              isAstNode(a) &&
              (a.type === 'ArrowFunctionExpression' || a.type === 'FunctionExpression')
          )
        ) {
          // React.memo(...) / forwardRef(...) / wrapper HOC
          const fnArg = (init.arguments as AnyNode[]).find(
            (a) => a.type === 'ArrowFunctionExpression' || a.type === 'FunctionExpression'
          );
          if (fnArg) {
            chunks.push(makeChunk(decl, name, 'function', isExported, fnArg));
          }
        }
      }
    }
  };

  for (const stmt of body) {
    if (stmt.type === 'ExportDefaultDeclaration') {
      const decl = stmt.declaration as AnyNode;
      if (isAstNode(decl)) {
        if (decl.type === 'FunctionDeclaration' && !decl.id) {
          chunks.push(makeChunk(decl, 'default', decl.async ? 'async_function' : 'function', true, decl));
        } else if (decl.type === 'ClassDeclaration' && !decl.id) {
          chunks.push(makeChunk(decl, 'default', 'class', true, undefined, true));
        } else if (decl.type === 'ArrowFunctionExpression' || decl.type === 'FunctionExpression') {
          chunks.push(makeChunk(decl, 'default', decl.async ? 'async_function' : 'function', true, decl));
        } else {
          processDecl(decl, true);
        }
      }
    } else if (stmt.type === 'ExportNamedDeclaration' && stmt.declaration) {
      processDecl(stmt.declaration as AnyNode, true);
    } else {
      processDecl(stmt, false);
    }
  }

  // Fallback module chunk for scripts without top-level declarations (e.g., index.js)
  if (chunks.length === 0 && source.trim().length > 0) {
    chunks.push(makeChunk(program, '<module>', 'module', false));
  }

  return {
    file_path: filePath,
    language,
    sha256: hash,
    line_count: lineCount,
    imports,
    imported_modules: Array.from(importedModules).sort(),
    import_bindings: importBindings,
    chunks,
    parse_error: null,
    parser_backend: '@babel/parser',
  };
}
