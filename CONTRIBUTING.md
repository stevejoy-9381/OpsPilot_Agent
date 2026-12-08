# Contributing to OpsPilot

OpsPilot is a **portfolio project** demonstrating bounded LLM incident investigation, deterministic policy validation, human-in-the-loop approval, isolated action execution, and independent recovery verification against a **synthetic 3-service Docker Compose lab**.

## Scope & Ground Rules

- All remediation actions target synthetic lab services (`gateway`, `orders`, `inventory`) only—never production infrastructure.
- Never commit real API keys, `.env` files, database files (`*.db`, `*.sqlite`), sealed evaluation archives (`*.gpg`, `*.age`), or raw sealed case data.
- Keep `agent/graph`, `agent/policy`, and `tools/` strictly isolated from `broker/` and `lab.admin`.

## Local Verification

```bash
# Backend lint, typecheck, and offline tests
make lint
make typecheck
make test

# Sealed-leak & security checks
uv run python scripts/check_no_sealed_leak.py
bash scripts/check_no_docker_socket.sh

# Frontend checks
make web-lint
make web-test
```

See [README.md](README.md) for full setup and Docker lab instructions.
