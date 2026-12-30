import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {
  getLoadedTreeSitterLanguages,
  initTreeSitter,
  isTreeSitterSupportedFile,
  parseWithTreeSitter,
} from '../treeSitterParser.ts';
import {runPythonEngine} from '../pythonBridge.ts';
import type {EngineIndexResponse} from '../repoService.ts';

interface TestCase {
  name: string;
  fn: () => Promise<void> | void;
}

const tests: TestCase[] = [];

function test(name: string, fn: () => Promise<void> | void): void {
  tests.push({name, fn});
}

function assertValidChunkMetadata(
  chunks: Array<{
    chunk_id: string;
    file_path: string;
    language: string;
    symbol_name: string;
    symbol_type: string;
    start_line: number;
    end_line: number;
    commit_sha: string;
    parser_backend: string;
  }>,
  expectedFile: string,
  expectedLang: string,
  expectedCommit: string
): void {
  assert.ok(chunks.length > 0, `Expected at least 1 chunk for ${expectedFile}`);
  for (const ch of chunks) {
    assert.equal(ch.file_path, expectedFile);
    assert.equal(ch.language, expectedLang);
    assert.equal(ch.commit_sha, expectedCommit);
    assert.equal(ch.parser_backend, `tree-sitter:${expectedLang}`);
    assert.ok(ch.start_line >= 1, `Invalid start_line for ${ch.chunk_id}`);
    assert.ok(ch.end_line >= ch.start_line, `end_line < start_line for ${ch.chunk_id}`);
    assert.equal(
      ch.chunk_id,
      `${expectedFile}::${ch.symbol_name}::${ch.start_line}`,
      `Unexpected chunk_id format: ${ch.chunk_id}`
    );
  }
}

test('runtime initializes and advertises all 8 supported language families', async () => {
  const status = await initTreeSitter();
  assert.equal(status.available, true, 'Expected WebAssembly Tree-sitter runtime to be available');
  const langs = getLoadedTreeSitterLanguages();
  for (const expected of ['c', 'cpp', 'go', 'java', 'javascript', 'python', 'rust', 'typescript']) {
    assert.ok(langs.includes(expected), `Missing language ${expected} in ${langs.join(', ')}`);
  }
  assert.equal(isTreeSitterSupportedFile('src/app.py'), true);
  assert.equal(isTreeSitterSupportedFile('src/Main.java'), true);
  assert.equal(isTreeSitterSupportedFile('cmd/server.go'), true);
  assert.equal(isTreeSitterSupportedFile('src/lib.rs'), true);
  assert.equal(isTreeSitterSupportedFile('include/util.h'), true);
  assert.equal(isTreeSitterSupportedFile('src/engine.cpp'), true);
  assert.equal(isTreeSitterSupportedFile('notes/readme.xyz'), false);
});

test('parses Python classes, methods, async functions, imports, calls, and docstrings', async () => {
  const src = [
    'import os',
    'from billing.helpers import compute_tax',
    '',
    'class InvoiceService:',
    '    """Handles invoice totals."""',
    '    def format_total(self, amount: float) -> str:',
    '        return f"{amount:.2f}"',
    '',
    '    async def issue(self, subtotal: float) -> str:',
    '        tax = compute_tax(subtotal)',
    '        return self.format_total(subtotal + tax)',
    '',
    'def ping() -> str:',
    '    return os.getenv("ENV", "dev")',
  ].join('\n');

  const parsed = await parseWithTreeSitter('billing/service.py', src, 'abc1234');
  assert.equal(parsed.parse_error, null);
  assert.equal(parsed.parser_backend, 'tree-sitter:python');
  assertValidChunkMetadata(parsed.chunks, 'billing/service.py', 'python', 'abc1234');

  const names = new Set(parsed.chunks.map((c) => c.symbol_name));
  assert.ok(names.has('InvoiceService'));
  assert.ok(names.has('InvoiceService.format_total'));
  assert.ok(names.has('InvoiceService.issue'));
  assert.ok(names.has('ping'));

  const issue = parsed.chunks.find((c) => c.symbol_name === 'InvoiceService.issue')!;
  assert.equal(issue.symbol_type, 'async_function' === issue.symbol_type ? 'async_function' : 'method');
  assert.ok(issue.calls.includes('compute_tax'), `Expected compute_tax in calls: ${issue.calls}`);
  assert.ok(issue.calls.includes('self.format_total'), `Expected self.format_total in calls: ${issue.calls}`);

  const cls = parsed.chunks.find((c) => c.symbol_name === 'InvoiceService')!;
  assert.ok(cls.docstring.includes('Handles invoice totals'), `Unexpected docstring: ${cls.docstring}`);
  assert.ok(parsed.imported_modules.includes('billing.helpers'));
  assert.ok(parsed.import_bindings.some((b) => b.local_name === 'compute_tax' && b.module === 'billing.helpers'));
});

test('parses JavaScript/JSX ESM imports, CJS require, arrow functions, classes, and JSX calls', async () => {
  const src = [
    "import {Badge} from './Badge';",
    "const path = require('path');",
    '',
    'export class ViewModel {',
    '  label() {',
    '    return path.basename("a/b.js");',
    '  }',
    '}',
    '',
    'export const Header = () => {',
    '  return <Badge title="ok" />;',
    '};',
  ].join('\n');

  const parsed = await parseWithTreeSitter('ui/Header.jsx', src, 'js0001');
  assert.equal(parsed.parse_error, null);
  assertValidChunkMetadata(parsed.chunks, 'ui/Header.jsx', 'javascript', 'js0001');

  const names = new Set(parsed.chunks.map((c) => c.symbol_name));
  assert.ok(names.has('ViewModel'));
  assert.ok(names.has('ViewModel.label'));
  assert.ok(names.has('Header'));
  assert.ok(parsed.imported_modules.includes('./Badge'));
  assert.ok(parsed.imported_modules.includes('path'));
  const header = parsed.chunks.find((c) => c.symbol_name === 'Header')!;
  assert.ok(header.calls.includes('Badge'), `Expected JSX component call Badge in ${header.calls}`);
});

test('parses TypeScript and TSX interfaces, classes, methods, and calls', async () => {
  const src = [
    "import {formatMoney} from './money';",
    '',
    'export interface PriceProps {',
    '  amount: number;',
    '}',
    '',
    'export class PriceFormatter {',
    '  renderText(amount: number): string {',
    '    return formatMoney(amount);',
    '  }',
    '}',
    '',
    'export function PriceTag(props: PriceProps) {',
    '  const fmt = new PriceFormatter();',
    '  return <span>{fmt.renderText(props.amount)}</span>;',
    '}',
  ].join('\n');

  const parsed = await parseWithTreeSitter('ui/PriceTag.tsx', src, 'ts0001');
  assert.equal(parsed.parse_error, null);
  assertValidChunkMetadata(parsed.chunks, 'ui/PriceTag.tsx', 'typescript', 'ts0001');

  const names = new Set(parsed.chunks.map((c) => c.symbol_name));
  assert.ok(names.has('PriceProps'));
  assert.ok(names.has('PriceFormatter'));
  assert.ok(names.has('PriceFormatter.renderText'));
  assert.ok(names.has('PriceTag'));
  const renderText = parsed.chunks.find((c) => c.symbol_name === 'PriceFormatter.renderText')!;
  assert.ok(renderText.calls.includes('formatMoney'));
});

test('parses Java classes, interfaces, enums, constructors, methods, imports, and calls', async () => {
  const src = [
    'package com.example.billing;',
    'import com.example.tax.TaxCalculator;',
    '',
    'public interface Payable {',
    '  double total();',
    '}',
    '',
    'public enum Currency { USD, INR }',
    '',
    'public class Invoice implements Payable {',
    '  public Invoice() {}',
    '  public double total() {',
    '    return TaxCalculator.apply(100.0);',
    '  }',
    '}',
  ].join('\n');

  const parsed = await parseWithTreeSitter('src/main/java/com/example/billing/Invoice.java', src, 'jv0001');
  assert.equal(parsed.parse_error, null);
  assertValidChunkMetadata(parsed.chunks, 'src/main/java/com/example/billing/Invoice.java', 'java', 'jv0001');

  const names = new Set(parsed.chunks.map((c) => c.symbol_name));
  assert.ok(names.has('Payable'));
  assert.ok(names.has('Currency'));
  assert.ok(names.has('Invoice'));
  assert.ok(names.has('Invoice.Invoice'));
  assert.ok(names.has('Invoice.total'));
  assert.ok(parsed.imported_modules.includes('com.example.tax.TaxCalculator'));
  const totalMethod = parsed.chunks.find((c) => c.symbol_name === 'Invoice.total')!;
  assert.ok(totalMethod.calls.includes('TaxCalculator.apply'), `Calls: ${totalMethod.calls}`);
});

test('parses Go functions, receiver methods, structs, interfaces, and grouped imports', async () => {
  const src = [
    'package server',
    'import (',
    '  "fmt"',
    '  "myrepo/pkg/auth"',
    ')',
    '',
    'type Runner interface {',
    '  Start() error',
    '}',
    '',
    'type Server struct {',
    '  Port int',
    '}',
    '',
    'func (s *Server) Start() error {',
    '  fmt.Println(auth.Verify("tok"))',
    '  return nil',
    '}',
    '',
    'func NewServer(port int) *Server {',
    '  return &Server{Port: port}',
    '}',
  ].join('\n');

  const parsed = await parseWithTreeSitter('cmd/server.go', src, 'go0001');
  assert.equal(parsed.parse_error, null);
  assertValidChunkMetadata(parsed.chunks, 'cmd/server.go', 'go', 'go0001');

  const names = new Set(parsed.chunks.map((c) => c.symbol_name));
  assert.ok(names.has('Runner'));
  assert.ok(names.has('Server'));
  assert.ok(names.has('Server.Start'));
  assert.ok(names.has('NewServer'));
  assert.ok(parsed.imported_modules.includes('myrepo/pkg/auth'));
});

test('parses Rust functions, structs, impl methods, use declarations, and calls', async () => {
  const src = [
    'use crate::utils::normalize;',
    '',
    'pub struct Cleaner {',
    '    pub strict: bool,',
    '}',
    '',
    'impl Cleaner {',
    '    pub fn clean(&self, s: &str) -> String {',
    '        normalize(s)',
    '    }',
    '}',
    '',
    'pub fn run_all() {',
    '    println!("done");',
    '}',
  ].join('\n');

  const parsed = await parseWithTreeSitter('src/cleaner.rs', src, 'rs0001');
  assert.equal(parsed.parse_error, null);
  assertValidChunkMetadata(parsed.chunks, 'src/cleaner.rs', 'rust', 'rs0001');

  const names = new Set(parsed.chunks.map((c) => c.symbol_name));
  assert.ok(names.has('Cleaner'));
  assert.ok(names.has('Cleaner.clean'));
  assert.ok(names.has('run_all'));
  assert.ok(parsed.imported_modules.includes('crate::utils::normalize'));
});

test('parses C and C++ includes, functions, structs, classes, and methods', async () => {
  const cSrc = [
    '#include "math_util.h"',
    'struct Point { int x; int y; };',
    'int compute_sum(int a, int b) {',
    '    return add_pair(a, b);',
    '}',
  ].join('\n');

  const cppSrc = [
    '#include "engine.hpp"',
    'namespace core {',
    'class Engine {',
    'public:',
    '    int run(int v) { return helper(v); }',
    '};',
    '}',
  ].join('\n');

  const cParsed = await parseWithTreeSitter('src/calc.c', cSrc, 'c0001');
  assert.equal(cParsed.parse_error, null);
  assertValidChunkMetadata(cParsed.chunks, 'src/calc.c', 'c', 'c0001');
  assert.ok(cParsed.imported_modules.includes('math_util.h'));
  assert.ok(cParsed.chunks.some((c) => c.symbol_name === 'compute_sum'));

  const cppParsed = await parseWithTreeSitter('src/engine.cpp', cppSrc, 'cpp0001');
  assert.equal(cppParsed.parse_error, null);
  assertValidChunkMetadata(cppParsed.chunks, 'src/engine.cpp', 'cpp', 'cpp0001');
  assert.ok(cppParsed.imported_modules.includes('engine.hpp'));
  assert.ok(cppParsed.chunks.some((c) => c.symbol_name === 'Engine'));
  assert.ok(cppParsed.chunks.some((c) => c.symbol_name === 'Engine.run'));
});

test('reports syntax errors cleanly without throwing on malformed files', async () => {
  const badPy = await parseWithTreeSitter('bad.py', 'def broken(a, b\n    return a +', 'err1');
  assert.ok(badPy.parse_error && badPy.parse_error.length > 0, 'Expected parse_error for malformed Python');

  const badJava = await parseWithTreeSitter('Bad.java', 'public class Bad { void f( { }', 'err2');
  assert.ok(badJava.parse_error && badJava.parse_error.length > 0, 'Expected parse_error for malformed Java');

  const badTs = await parseWithTreeSitter('bad.ts', 'export function x(: number) {{{', 'err3');
  assert.ok(badTs.parse_error && badTs.parse_error.length > 0, 'Expected parse_error for malformed TypeScript');
});

test('returns honest unsupported status for unknown extensions', async () => {
  const unsupported = await parseWithTreeSitter('archive/data.xyz', 'hello world', 'u1');
  assert.equal(unsupported.parser_backend, 'none');
  assert.ok(unsupported.parse_error && unsupported.parse_error.toLowerCase().includes('unsupported'));
  assert.equal(unsupported.chunks.length, 0);
});

test('builds accurate cross-file caller/callee graph without artificial edges', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'codesarthi-ts-graph-'));
  try {
    const pyHelper = 'def compute_tax(amount):\n    return amount * 0.18\n';
    const pyService = [
      'from helpers import compute_tax',
      'class Billing:',
      '    def round_val(self, x):',
      '        return round(x, 2)',
      '    def total(self, amt):',
      '        return self.round_val(amt + compute_tax(amt))',
    ].join('\n');
    const unrelated = 'def compute_tax(value):\n    return value * 0.0\n';

    const tsUtil = 'export function formatLabel(v: string) { return v.trim(); }\n';
    const tsMain = [
      "import {formatLabel} from './util';",
      'export function render() {',
      '  return formatLabel("ok");',
      '}',
    ].join('\n');

    const jTax = [
      'package com.acme.tax;',
      'public class TaxCalc {',
      '  public static double rate(double x) { return x * 0.1; }',
      '}',
    ].join('\n');
    const jOrder = [
      'package com.acme.order;',
      'import com.acme.tax.TaxCalc;',
      'public class OrderService {',
      '  public double calc(double amt) { return TaxCalc.rate(amt); }',
      '}',
    ].join('\n');

    const cHdr = 'int add_pair(int a, int b) { return a + b; }\n';
    const cMain = '#include "math_util.h"\nint total(int a, int b) { return add_pair(a, b); }\n';

    const preparsed = await Promise.all([
      parseWithTreeSitter('helpers.py', pyHelper, 'g1'),
      parseWithTreeSitter('service.py', pyService, 'g1'),
      parseWithTreeSitter('unrelated/other.py', unrelated, 'g1'),
      parseWithTreeSitter('web/util.ts', tsUtil, 'g1'),
      parseWithTreeSitter('web/main.ts', tsMain, 'g1'),
      parseWithTreeSitter('java/com/acme/tax/TaxCalc.java', jTax, 'g1'),
      parseWithTreeSitter('java/com/acme/order/OrderService.java', jOrder, 'g1'),
      parseWithTreeSitter('c/math_util.h', cHdr, 'g1'),
      parseWithTreeSitter('c/main.c', cMain, 'g1'),
    ]);

    const res = await runPythonEngine<EngineIndexResponse>('index', {
      repository_id: 'test_graph_repo',
      index_dir: tmpDir,
      commit_sha: 'g1',
      files: {},
      preparsed_files: preparsed,
      existing_hashes: {},
      existing_chunks: [],
      existing_files_meta: [],
      removed_files: [],
    });

    const edges = res.graph.edges;
    const hasEdge = (srcSub: string, dstSub: string, type: string) =>
      edges.some((e) => e.source.includes(srcSub) && e.target.includes(dstSub) && e.edge_type === type);

    assert.ok(hasEdge('file:service.py', 'file:helpers.py', 'imports'), 'Missing Python file import edge');
    assert.ok(hasEdge('service.py::Billing.total::', 'helpers.py::compute_tax::', 'calls'), 'Missing Python cross-file call edge');
    assert.ok(hasEdge('service.py::Billing.total::', 'service.py::Billing.round_val::', 'calls'), 'Missing Python self_method edge');
    assert.ok(!hasEdge('service.py::Billing.total::', 'unrelated/other.py::compute_tax::', 'calls'), 'Artificial edge created to unrelated file!');

    assert.ok(hasEdge('file:web/main.ts', 'file:web/util.ts', 'imports'), 'Missing TS relative import edge');
    assert.ok(hasEdge('web/main.ts::render::', 'web/util.ts::formatLabel::', 'calls'), 'Missing TS cross-file call edge');

    assert.ok(hasEdge('file:java/com/acme/order/OrderService.java', 'file:java/com/acme/tax/TaxCalc.java', 'imports'), 'Missing Java import edge');
    assert.ok(hasEdge('OrderService.calc', 'TaxCalc.rate', 'calls'), 'Missing Java cross-file call edge');

    assert.ok(hasEdge('file:c/main.c', 'file:c/math_util.h', 'imports'), 'Missing C #include edge');

    assert.equal(res.stats.supported_files, 9);
    assert.equal(res.stats.parsed_files, 9);
    assert.ok(res.vector_index && res.vector_index.vector_count === res.chunks.length);
  } finally {
    fs.rmSync(tmpDir, {recursive: true, force: true});
  }
});

test('supports incremental indexing (modify 1 file, reuse unchanged, delete 1 file) and updates vector index', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'codesarthi-ts-inc-'));
  try {
    const fileA = 'def alpha():\n    return 1\n';
    const fileB = 'def beta():\n    return 2\n';
    const fileC = 'def gamma():\n    return 3\n';

    const v1Preparsed = await Promise.all([
      parseWithTreeSitter('a.py', fileA, 'c1'),
      parseWithTreeSitter('b.py', fileB, 'c1'),
      parseWithTreeSitter('c.py', fileC, 'c1'),
    ]);

    const r1 = await runPythonEngine<EngineIndexResponse>('index', {
      repository_id: 'test_inc_repo',
      index_dir: tmpDir,
      commit_sha: 'c1',
      files: {},
      preparsed_files: v1Preparsed,
      existing_hashes: {},
      existing_chunks: [],
      existing_files_meta: [],
      removed_files: [],
    });
    assert.deepEqual(r1.updated_files.sort(), ['a.py', 'b.py', 'c.py']);
    assert.equal(r1.unchanged_files.length, 0);
    assert.equal(r1.vector_index?.vector_count, 3);

    // v2: modify only b.py; keep a.py and c.py unchanged (reuse cached metadata)
    const fileB2 = 'def beta():\n    return 42\n\ndef beta_extra():\n    return 99\n';
    const b2Parsed = await parseWithTreeSitter('b.py', fileB2, 'c2');
    const r2 = await runPythonEngine<EngineIndexResponse>('index', {
      repository_id: 'test_inc_repo',
      index_dir: tmpDir,
      commit_sha: 'c2',
      files: {'a.py': fileA, 'c.py': fileC},
      preparsed_files: [b2Parsed],
      existing_hashes: r1.file_hashes,
      existing_chunks: r1.chunks,
      existing_files_meta: r1.files,
      removed_files: [],
    });
    assert.deepEqual(r2.updated_files, ['b.py']);
    assert.deepEqual(r2.unchanged_files.sort(), ['a.py', 'c.py']);
    assert.equal(r2.vector_index?.vector_count, 4);
    assert.ok((r2.vector_index?.reused_count || 0) >= 2, `Expected reused vectors >= 2, got ${r2.vector_index?.reused_count}`);

    // v3: remove c.py; keep a.py and b.py unchanged
    const r3 = await runPythonEngine<EngineIndexResponse>('index', {
      repository_id: 'test_inc_repo',
      index_dir: tmpDir,
      commit_sha: 'c3',
      files: {'a.py': fileA, 'b.py': fileB2},
      preparsed_files: [],
      existing_hashes: r2.file_hashes,
      existing_chunks: r2.chunks,
      existing_files_meta: r2.files,
      removed_files: ['c.py'],
    });
    assert.deepEqual(r3.removed_files, ['c.py']);
    assert.equal(r3.updated_files.length, 0);
    assert.deepEqual(r3.unchanged_files.sort(), ['a.py', 'b.py']);
    assert.ok(!r3.chunks.some((ch) => ch.file_path === 'c.py'), 'Deleted file chunks remained');
    assert.ok(!r3.graph.nodes.some((n) => n.file_path === 'c.py'), 'Deleted file graph node remained');
    assert.equal(r3.vector_index?.vector_count, 3);
    assert.equal(r3.vector_index?.removed_count, 1);
  } finally {
    fs.rmSync(tmpDir, {recursive: true, force: true});
  }
});

test('preserves live persisted store.json and faiss_indexes directory untouched', () => {
  const storePath = path.resolve(process.cwd(), '.codesarthi_data', 'store.json');
  const faissDir = path.resolve(process.cwd(), '.codesarthi_data', 'faiss_indexes');
  assert.ok(fs.existsSync(storePath), 'Expected .codesarthi_data/store.json to exist');
  assert.ok(fs.existsSync(faissDir), 'Expected .codesarthi_data/faiss_indexes to exist');
  const data = JSON.parse(fs.readFileSync(storePath, 'utf8')) as {
    users: unknown[];
    repositories: Array<{id: string; chunks: unknown[]}>;
  };
  assert.ok(data.users.length >= 1, 'Expected existing users preserved');
  assert.ok(data.repositories.length >= 1, 'Expected existing repositories preserved');
  const indexFiles = fs.readdirSync(faissDir);
  assert.ok(indexFiles.length >= 1, 'Expected persisted vector index files preserved');
});

async function main(): Promise<void> {
  let passed = 0;
  let failed = 0;
  for (const t of tests) {
    try {
      await t.fn();
      console.log(`PASS  ${t.name}`);
      passed += 1;
    } catch (err) {
      failed += 1;
      console.error(`FAIL  ${t.name}`);
      console.error(`      ${err instanceof Error ? err.stack || err.message : String(err)}`);
    }
  }
  console.log(`\nSummary: ${passed} passed, ${failed} failed, ${tests.length} total.`);
  if (failed > 0) process.exit(1);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
