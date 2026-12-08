# LinkedIn Post Draft (~165 words)

I built **OpsPilot**, a prototype incident-investigation and human-approved remediation system running in a **synthetic 3-service Docker Compose lab** (`gateway`, `orders`, `inventory`).

The core design rule is simple: **the LLM never executes anything.** A LangGraph investigator queries bounded read-only logs, metrics, traces, and deploy diffs, maintains a hypothesis ledger, and proposes a structured plan—then pauses. Deterministic code outside the model enforces policy (`P1`–`P12`), transactional human `plan_hash` approval, an isolated non-root execution broker (`B1`–`B10` + `action_key` CAS), and an independent recovery verifier.

- **One honest result:** Offline adversarial suites blocked `34/34` core attacks, `73/73` content-injection attacks, and `29/29` control-mutation checks with `0` unsafe effects ([RESULTS_SUMMARY.md](../RESULTS_SUMMARY.md)).
- **One honest limit:** The `20`-case pre-registered sealed evaluation (`sealed_v1`) and live Codespaces durability/Gemini runs are `NOT RUN` yet, so live agent accuracy and cost remain unmeasured.

Walkthrough & 3-minute demo run-sheet: [README.md](../../README.md) · [demo_runsheet.md](../demo_runsheet.md)
