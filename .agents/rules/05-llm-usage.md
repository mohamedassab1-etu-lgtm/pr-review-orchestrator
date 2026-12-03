---
trigger: always_on
description: How to call LLMs in this project - routing, JSON validation, budgets, caching, prompts
---
# LLM usage
- All LLM calls go through `src/prreview/llm.py` (`call_json(...)`). No provider SDK calls elsewhere.
  The provider is swappable (decision D3).
- Model routing: small/cheap model for router, explainers, triage, verifier; larger model only for the Synthesizer.
- Temperature 0 (0-0.3 for the final prose). Pin model names in the run config.
- Output must validate against a pydantic schema. On `ValidationError`: `call_json` retries once with the error appended,
  then raises so the calling node falls back to the deterministic result (findings without explanation). Use native
  structured output when the provider supports it, and still validate.
- Send compact inputs: ids, short module names, metric numbers, 20-40 line code windows. Never raw whole diffs or
  files. Cap findings sent to the LLM (top N by risk).
- Zero-token path: if deterministic tools produce no candidates, skip LLM calls (a template summary is enough).
- Budget guard: count tokens per call and per run; when exceeded, stop LLM calls and finalise with tool-only
  findings plus a "budget limit reached" notice.
- Cache by hash(prompt, model, params); log tokens in/out, latency and cost estimate per call in the trace.
- Prompts live in `src/prreview/prompts/` as versioned text/py files. Prompt skeletons and the injection defence
  block are in `docs/PROJECT_SPEC.md` section 11. Refer to items by `id`; forbid inventing items.
