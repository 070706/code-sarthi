# Tree-sitter Repository Parsing Module

CodeSarthi parses repository source files into structured code chunks and builds a verified cross-file dependency and call graph without requiring any paid API or cloud service.

## Architecture

- **Primary parser (`server/treeSitterParser.ts`):** Uses real WebAssembly Tree-sitter (`web-tree-sitter@0.25.10`) with prebuilt grammars from `tree-sitter-wasms@0.1.13`.
  - Note: `web-tree-sitter` is pinned to `0.25.10` to stay ABI-compatible with the `0.20.x` WASM grammars shipped by `tree-sitter-wasms@0.1.13`.
- **Pipeline integration (`server/repoService.ts` & `server/github.ts`):** Initializes Tree-sitter during server startup and repository indexing, filters supported extensions during GitHub discovery/refresh, and reuses unchanged files via SHA-256 content hashes.
- **Fallback parsers:** If Tree-sitter WASM is unavailable at runtime, JavaScript/TypeScript files fall back to `@babel/parser` (`server/jsParser.ts`) and Python files fall back to Python's stdlib `ast` parser (`engine/codesarthi_engine.py`).
- **Optional native Python parser (`codesarthi/src/indexer/parser.py`):** Preserved for standalone Python deployments where `tree-sitter` / `tree-sitter-python` are installed via `pip`.

## Supported Languages & Extensions

| Language | Extensions | Grammar |
| --- | --- | --- |
| Python | `.py` | `tree-sitter-python.wasm` |
| JavaScript | `.js`, `.jsx`, `.mjs`, `.cjs` | `tree-sitter-javascript.wasm` |
| TypeScript | `.ts`, `.mts`, `.cts` | `tree-sitter-typescript.wasm` |
| TSX | `.tsx` | `tree-sitter-tsx.wasm` |
| Java | `.java` | `tree-sitter-java.wasm` |
| Go | `.go` | `tree-sitter-go.wasm` |
| Rust | `.rs` | `tree-sitter-rust.wasm` |
| C | `.c`, `.h` | `tree-sitter-c.wasm` |
| C++ | `.cpp`, `.cc`, `.cxx`, `.hpp`, `.hxx` | `tree-sitter-cpp.wasm` |

## Extracted Symbols & Chunk Schema

Every parsed symbol is emitted with a stable identifier (`<file_path>::<symbol_name>::<start_line>`) and metadata:

- `chunk_id`, `file_path`, `language`, `commit_sha`
- `symbol_name`, `symbol_type` (`function`, `async_function`, `method`, `class`, `interface`, `struct`, `enum`, `module`)
- `start_line`, `end_line` (1-based inclusive)
- `signature`, `docstring`, `imports`, `calls`, `code`
- `parser_backend` (`tree-sitter:<language>`)

Files with top-level statements and no named symbol declarations emit a `<module>` chunk when there are no syntax errors.

## Dependency & Call Graph Construction

`engine/codesarthi_engine.py` (`build_dependency_graph`) constructs edges strictly from parsed imports and enclosing scopes—never by guessing bare symbol names across unrelated files:

- **Python:** Relative and absolute module/package imports (`from mod import fn`, `from . import sub`, `src/` roots).
- **JavaScript / TypeScript:** Relative ESM `import`, re-export, and CommonJS `require(...)` specifiers (external npm packages ignored).
- **Java:** Package/class imports (`com.example.pkg.ClassName`, wildcards, static imports).
- **Go:** Multi-segment repo import paths matching indexed `.go` package directories (stdlib single-segment names ignored).
- **Rust:** `crate::`, `self::`, and `super::` module paths resolving to `.rs` or `mod.rs`.
- **C / C++:** `#include` paths resolved relative to the file, repo root, `include/`, or `src/`.

Edge resolution labels: `imported_module`, `same_file`, `self_method`, `imported_symbol`, `imported_module_attr`.

## Incremental Indexing & Persistence

1. Each file's SHA-256 hash is compared against previously indexed metadata (`repo.indexedFiles` / `repo.fileHashes`).
2. Unchanged files reuse their cached chunks, import bindings, and vector embeddings without reparsing.
3. Modified or newly added supported files are parsed with Tree-sitter and passed to the Python engine via `preparsed_files`.
4. Deleted files are removed from `chunks`, the dependency graph, and the local vector index (`LocalVectorIndex` in `.codesarthi_data/faiss_indexes/`, using FAISS CPU when installed or binary float32 dense cosine similarity fallback otherwise).

## Error & Unsupported File Handling

- Malformed syntax sets `parse_error` with line/column location derived from the Tree-sitter syntax tree error node without crashing indexing.
- Unsupported extensions return `parser_backend: "none"` and an explicit `Unsupported language extension` message (never fabricated chunks).

## Runtime Status & Tests

- `GET /api/status` reports `treeSitterAvailable` and `treeSitterLanguages` reflecting live runtime initialization.
- Run the automated test suite (uses temporary directories and never modifies `.codesarthi_data/store.json` or existing vector indexes):

```bash
npx tsx server/__tests__/treeSitter.test.ts
```
