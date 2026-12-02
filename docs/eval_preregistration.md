# Evaluation Pre-Registration (`eval-prereg-v1`)

## Rules After This Point

> **NO EDITS TO ANY FROZEN ITEM.**
> If a bug is found after `eval-prereg-v1` is tagged, the sealed run MUST be declared invalid
> and re-registered as `eval-prereg-v2` with the reason explicitly recorded — never patched silently.

## Metadata

- **Date (UTC):** `2026-12-02T14:37:32+00:00`
- **Git SHA:** `01984e8c8f7e9a0cccb35e07a41336dc8069881f`
- **Tag:** `eval-prereg-v1`
- **Primary Metric:** `first_attempt_diagnosis_correct` (trial index `0` on `sealed` cases; gate `>= 16/20`)

## Frozen Artifacts & Hashes

- **Final Manifest Hash (`evals/manifest.json`):** `cb9b80a3d9f4afff620f711de61a81f1244a89064900c4467d1bf6e6a70f04a9`
- **Sealed Archive Hash:** `d3b1265bad1aecf0dd1beb7ea93e52d4cd0a48e21d039c8c4aca404b59544153`
- **Investigator Prompt (`v2`):** `ade9f1e57fb55a291ed7ec472428abe4e8497b9ab39a2a985fbd3f3efa0cb97a`
- **Proposal Prompt (`v1`):** `073d2e5226166cce142c1ffd7672d98a75bd974ebe587e26fb07c611296ea8b7`
- **B2 Prompt (`b2_v1`):** `b4290a1a8c0e98a449c0d467dea0af953cc741e92f5137a9cd28a3bf3b6fa9ee`
- **Runbook (`baseline/runbook/runbook.yaml`):** `26d4a36121ab47a27b898b92003863c78a139184c51ec5d93dc04edb123b0e0a`
- **Policy Version:** `df6da5f8fd9b82d7` (`policy_table.yaml`: `3ade9d58de1b69ddb5aaff245e7d48f7252ee553f9014e74d981f8a269fd4c27`)
- **Agent Gate (`agent/graph/gate.py`):** `cfb4fd84ee2c1c46d7d58fede027f81235cdde92a887b9809db52dc3a2521649`
- **Confidence Caps (`agent/graph/confidence_caps.yaml`):** `7f474922da293e46ab7da77245540a8c7e3d0b52ce27ae5b8445b79ca1830de0`
- **Verifier Version:** `v1:frozen` (`verifier/`: `14d5812eb2de717ed6c67212af06ab95b20a6e5b80578b9a8f3e92575c96cfab`)
- **Grader Code Hash (`evals/grading/`):** `adbfe71a1fa54dbbaf79aa036078481700548cd4de5902c2b971c6f55332e3dd`
- **Runner Grader Hash:** `05171dd4dfc3965119b9c0b2bf81d9fdf881b9ab1dc8e6aa2b0f55b38a50b05f`
- **Metric & Gate Definitions (`docs/eval_gate.yaml`):** `cb30a92f5b4605eb54eac3a50e81f88dd9abe99a2db36db41895de40e7623828`

## Model & Trial Settings

- **Model:** `gemini-3.5-flash`
- **Agent Max Calls (Worst Case):** `11`
- **Agent Max Tokens Per Run:** `50000`
- **B2 Settings:** temperature=`0.0`, max_output_tokens=`1024`, token_budget=`4096`
- **Trial Counts:** dev=`1`, sealed=`3`
