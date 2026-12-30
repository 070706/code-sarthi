# CodeSarthi Task 6 — Noise Reduction Report

This report documents the audit, validation-only calibration, and before/after evaluation of CodeSarthi's additive Task 6 noise reduction engine (`engine/v3_noise_reduction.py`). The original `engine/codesarthi_v3.py`, `codesarthi/training/data/prepared/test.jsonl`, and `codesarthi/evaluation/benchmarks/task2_v1/baseline_results.json` were preserved unmodified.

## 1. Audit of Existing V3 & Legacy Filtering

Auditing `engine/codesarthi_v3.py::validate_findings_v3()` and `codesarthi/src/filtering/noise_filter.py` uncovered five concrete gaps:

1. **Flat confidence gate ran before evidence & safety checks** — a single hardcoded `0.65` cutoff (not calibrated on validation data) could suppress valid high/critical defects backed by verified sinks.
2. **Evidence line-number fallback loophole** — `validate_findings_v3()` allowed a finding with an incorrect line number to pass if its evidence string appeared elsewhere in `diff_text`; legacy `NoiseFilter` did not validate line numbers at all.
3. **Single-signal deduplication** — legacy `NoiseFilter` relied solely on `SequenceMatcher` similarity of `issue` text, missing paraphrased duplicates sharing the same verbatim evidence or overlapping line ranges.
4. **Missing post-filter semantic false-positive guards** — V3 checked some safe patterns only during AST generation, leaving arbitrary LLM/V2/static candidate findings unfiltered for unsupported security claims, parameterized SQL, sanitization, narrow/re-raised exceptions, named constants, and SHA-256 ETags/checksums.
5. **No validation-split calibration or before/after audit trail** — thresholds lacked empirical selection and per-stage drop attribution.

## 2. Additive Task 6 Design (`engine/v3_noise_reduction.py`)

Findings pass through four ordered stages:

1. **Strict Line-Window Evidence Validation** — requires non-empty verbatim evidence inside `[line - 2, line + 2]` when source files exist; closes the `diff_ws` loophole.
2. **Semantic Claim & Safe-Pattern Guards**:
   - Rejects **unsupported security claims** without a real sink (string normalization, display formatting, escaped JSX, generic claims).
   - Allows **safe parameterized SQL** (including AST-verified dynamic `IN ({marks})` placeholders), `DOMPurify.sanitize`, `html.escape`, `ast.literal_eval`, `yaml.safe_load`, and `is_relative_to` path guards.
   - Distinguishes **narrow handlers (`except ValueError: return 0`) and explicit re-raises / contextual logging** from bare `except:`, swallowed `except Exception: pass`, and genuine skipped-rollback transaction bugs.
   - Distinguishes **legitimate named `UPPER_CASE` constants, constant reuse, trivial literals, and normal `return` statements** from unexplained magic numbers.
   - Distinguishes **SHA-256/SHA-512/BLAKE2 ETags & checksums** from insecure SHA-256/MD5/SHA-1 **password hashing**.
   - Distinguishes **HTTP `.get(url, timeout=...)` and `dict.get(key, default)`** from unchecked `Optional dict.get()` attribute access.
3. **Severity-Aware Calibrated Confidence Gate** — separate thresholds per severity with a `high_severity_verified_floor` override (`0.45`) that protects verified high/critical findings backed by real line evidence and a confirmed hazardous sink.
4. **Multi-Signal Duplicate & Overlap Detection** — ranks strongest findings first, then collapses duplicates by issue similarity, identical normalized evidence overlap, or overlapping line span in the same defect family (recording `duplicate_of` metadata).

## 3. Validation-Only Calibration (Frozen Test Never Touched)

Thresholds were selected via a **54-combination grid search** strictly on `codesarthi/training/data/prepared/validation.jsonl` (15 examples: 9 positive, 6 negative; 33 calibration candidates). The frozen 14-example test set (`test.jsonl`) was **never used for tuning** (SHA-256 verified unchanged: `368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a`).

**Selected configuration:**
- `min_confidence_low`: `0.65`
- `min_confidence_medium`: `0.58`
- `min_confidence_high`: `0.50`
- `high_severity_verified_floor`: `0.45`
- `issue_similarity_threshold`: `0.65`
- `evidence_line_window`: `2`

**Why we do NOT blindly raise confidence thresholds (Validation Calibration Split):**

| Strategy | Precision | Recall | F1 | False-Alarm Rate | High-Sev Recall |
|---|---:|---:|---:|---:|---:|
| Before (unfiltered) | `0.3913` | `1.0000` | `0.5625` | `0.5833` | `1.0000` |
| Naive flat `0.85` cutoff (no semantic guards) | `0.0000` | `0.0000` | `0.0000` | `0.2500` | `0.0000` |
| **After Task 6 (calibrated multi-stage)** | **`0.9000`** | **`1.0000`** | **`0.9474`** | **`0.0417`** | **`1.0000`** |

## 4. Before vs After Evaluation Results

### A. Noise-Stress Evaluation Set (37 candidates: 14 genuine, 23 noisy/FP/duplicate)
Saved at `codesarthi/evaluation/benchmarks/task6_noise/noise_stress_candidates.jsonl`:

| Strategy | Precision | Recall | F1 | False-Alarm Rate | High-Sev Recall |
|---|---:|---:|---:|---:|---:|
| Before (unfiltered) | `0.4118` | `1.0000` | `0.5833` | `0.8696` | `1.0000` |
| Naive flat `0.85` cutoff (no semantic guards) | `0.3810` | `0.5714` | `0.4571` | `0.5652` | `0.7000` |
| **After Task 6 Noise Reduction** | **`1.0000`** | **`1.0000`** | **`1.0000`** | **`0.0000`** | **`1.0000`** |

Drop breakdown (23/23 noisy candidates removed, 0/14 real defects lost):
- `duplicate_finding`: 3
- `unsupported_security_claim`: 3
- `safe_parameterized_or_sanitized`: 3
- `evidence_line_mismatch`: 2
- `safe_parameterized_query`: 2
- `safe_checksum_or_etag_hash`: 2
- `missing_code_evidence`: 1
- `safe_input_normalization`: 1
- `safe_narrow_exception_handler`: 1
- `safe_exception_reraise`: 1
- `legitimate_named_constant`: 1
- `legitimate_constant_reuse`: 1
- `normal_return_false_positive`: 1
- `below_confidence_threshold`: 1

### B. Task 2 Benchmark (100 items: 60 defective, 40 clean) — Preserved Baseline Comparison

| System | Precision | Recall | F1 | False-Alarm Rate |
|---|---:|---:|---:|---:|
| V2 Static — before | `0.7333` | `0.1833` | `0.2933` | `0.1000` |
| **V2 Static — after Task 6** | **`1.0000`** | `0.1667` | `0.2857` | **`0.0000`** |
| V2 Graph — before | `0.7368` | `0.2333` | `0.3544` | `0.1250` |
| **V2 Graph — after Task 6** | **`0.9286`** | `0.2167` | `0.3514` | **`0.0250`** |
| V3 Default — before (preserved) | `1.0000` | `0.7167` | `0.8350` | `0.0000` |
| **V3 Default — after Task 6** | **`1.0000`** | **`0.7167`** | **`0.8350`** | **`0.0000`** |

Notes: On V2 Static and V2 Graph, Task 6 eliminated **4 of 4** (static) and **4 of 5** (graph) false alarms on clean code (HTTP `.get()`, `dict.get()` with default, and parameterized `IN` query). One V2 claim (`t2-def-041`: `requests.get(url).json()`) was accurately rejected as a mislabeled `"Optional dict.get()"` claim; V3 properly flags `t2-def-041` as a missing-timeout reliability defect. Original V3 recall (`0.7167`), precision (`1.0000`), F1 (`0.8350`), and critical `new Function()` detection (`t2-def-058`) were completely preserved.

### C. Frozen V1 Test Set (14 items — Evaluation ONLY, Never Tuned)

| System | Precision | Recall | F1 | False-Alarm Rate |
|---|---:|---:|---:|---:|
| V3 — before Task 6 | `1.0000` | `0.4444` | `0.6154` | `0.0000` |
| V3 — after Task 6 | `1.0000` | `0.4444` | `0.6154` | `0.0000` |

## 5. Artifacts & Reproduction

- Engine: `engine/v3_noise_reduction.py`
- Calibration & Evaluator: `codesarthi/evaluation/evaluate_task6_noise_reduction.py`
- Stress Dataset: `codesarthi/evaluation/benchmarks/task6_noise/noise_stress_candidates.jsonl`
- JSON Report: `codesarthi/evaluation/benchmarks/task6_noise/noise_reduction_report.json`
- Independent Tests: `npx tsx server/__tests__/task6NoiseReduction.test.ts` (11/11 passed)
