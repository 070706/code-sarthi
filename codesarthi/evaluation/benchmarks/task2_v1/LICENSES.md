# CodeSarthi Task 2 Benchmark (`task2-bench-v1.0.0`) — Licenses & Provenance

This benchmark strictly distinguishes **project-authored synthetic examples** from **minimal reconstructions of published permissive/public advisories**.

| Source ID | Origin Type | Count | License | Reference |
|---|---|---:|---|---|
| `codesarthi_task2_synthetic` | `synthetic` (`is_synthetic: true`) | 90 | CC0-1.0 | Project-authored realistic PR changes (`codesarthi/evaluation/build_task2_benchmark.py`). |
| `mitre_cwe_examples` | `public_advisory_minimal` (`is_synthetic: false`) | 5 | MITRE CWE Usage Terms (Attribution) | https://cwe.mitre.org/ (CWE-22, CWE-78, CWE-89, CWE-798). |
| `pyyaml_cve_advisory` | `public_advisory_minimal` (`is_synthetic: false`) | 3 | MIT | https://github.com/yaml/pyyaml/commit/7b68405c81db889f83c32846462b238ccae5be80 (CVE-2017-18342, CVE-2020-14343). |
| `bandit_official_rules` | `public_advisory_minimal` (`is_synthetic: false`) | 2 | Apache-2.0 | https://bandit.readthedocs.io/en/latest/plugins/index.html (B307, B605). |

## Transparency Note
- Items marked `public_advisory_minimal` are **minimal self-contained reconstructions** of the published vulnerability patterns referenced by CWE/CVE/Bandit IDs, **not** verbatim multi-file upstream git commits. No synthetic or guessed git commit SHAs are invented.
- All clean items (`40/100`) have `expected_findings: []`.
- Zero items are copied from V1 or V2 training splits (`prepared/`, `prepared_v2/`) or from the frozen 14-example V1 test set (`test.jsonl`).
