# Prompt Optimization Benchmark Results

**Date:** 2026-05-19  
**Issue:** #1 — Prompt optimization (<120s/symbol target on Contabo CPU)  
**Conclusion:** TOON encoding implemented. Local GPU cluster replaces Contabos as primary path.

---

## What Was Tested

Two prompt formats against real `raw_inputs` rows from the DB:

- **JSON** — current `_build_prompt()`: `json.dumps(raw_inputs, indent=2)` (865 avg tokens)
- **TOON** — new `_build_prompt_toon()`: TOON-encoded with YAML scalars + CSV tables (301 avg tokens)

TOON reference: https://github.com/toon-format/toon

---

## Token Reduction (no Ollama needed)

| Symbol | JSON tokens | TOON tokens | Reduction |
|--------|------------|-------------|-----------|
| NWE | 853 | 306 | 64.1% |
| CC | 957 | 337 | 64.8% |
| ACM | 1043 | 335 | 67.9% |
| RDN | 754 | 266 | 64.7% |
| LKFT | 719 | 262 | 63.6% |
| **Average** | **865** | **301** | **65.0%** |

---

## Live Timing Results (qwen2.5:7b, `--live` flag)

### DIXTER — RTX 2070 Super 8GB (full GPU)

| Symbol | JSON s | TOON s | Speedup |
|--------|--------|--------|---------|
| NWE | 7.8 | 3.4 | 2.32x |
| CC | 3.3 | 3.1 | 1.09x |
| ACM | 3.2 | 4.2 | 0.96x |
| RDN | 4.6 | 2.7 | 1.69x |
| LKFT | 3.0 | 2.6 | 1.32x |
| **Avg** | **4.4s** | **3.2s** | **1.41x** |

### dixter-pc — GTX 1660 Ti 6GB (full GPU, post speacher PR #588)

Model: `qwen2.5:7b` (4.7GB fits in 6GB VRAM after local-stt on-demand VRAM fix)

| Symbol | JSON s | TOON s | Speedup |
|--------|--------|--------|---------|
| NWE | 30.6 | 11.3 | 2.71x |
| CC | 18.2 | 16.9 | 1.07x |
| ACM | 21.2 | 13.3 | 1.60x |
| RDN | 16.5 | 12.1 | 1.37x |
| LKFT | 15.9 | 12.5 | 1.28x |
| **Avg** | **20.5s** | **13.2s** | **1.61x** |

*Before PR #588: qwen2.5:7b only got 1.5GB VRAM (Whisper large-v3 holding 3GB) → 2.4 tok/s. After: 4.7GB full GPU → 20.8 tok/s.*

### Contabo-01 — CPU-only (no GPU, qwen2.5:7b)

| Symbol | JSON s | TOON s | Speedup |
|--------|--------|--------|---------|
| NWE | 332.4 | 199.4 | 1.67x |
| CC | 409.9 | 205.3 | 2.00x |
| ACM | 265.8 | 104.6 | 2.54x |
| RDN | 199.1 | 92.9 | 2.14x |
| LKFT | 183.8 | 91.7 | 2.00x |
| **Avg** | **278.2s** | **138.8s** | **2.07x** |

---

## Summary

| Machine | TOON s/symbol | 40 symbols | 1,528 symbols | 120s target |
|---------|--------------|------------|---------------|-------------|
| DIXTER GPU | 3.2s | ~2 min | ~81 min | ✅ trivial |
| dixter-pc GPU | 13.2s | ~9 min | ~336 min | ✅ easily |
| Both parallel | — | ~90s | ~85 min | ✅ |
| C01 CPU | 138.8s | — | — | ⚠️ not reliable (NWE 199s, CC 205s) |

---

## Decisions

**TOON is the default prompt format** — `PROMPT_FORMAT=toon` env var (set to `json` to revert).

**Local GPU cluster is the primary sweep path:**
- Daily 40 symbols → DIXTER alone (~2 min)
- Extended 200 symbols → DIXTER alone (~11 min)  
- Weekly 1,528 symbols → DIXTER + dixter-pc parallel (~85 min)

**Contabos are overflow/redundancy only** — must use Orchestrator (shared with RL training). TOON alone is insufficient for the 120s target on CPU. Issue #2 (smaller model: qwen2.5:3b / gemma2:2b) needed before re-enabling Contabo dispatch.

---

## Related

- `packages/cfd/src/cfd/prompt_toon.py` — TOON encoder
- `packages/cfd/src/cfd/research.py` — `_build_prompt_toon()` + `PROMPT_FORMAT` switch
- `scripts/benchmark_prompt.py` — reproduce with `python scripts/benchmark_prompt.py --live`
- GitHub issue #72 — dixter-pc VRAM fix (speacher PR #588)
- GitHub issue #2 — model benchmarking (next step for Contabo path)
