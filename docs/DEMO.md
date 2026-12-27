# DEMO.md: the 5-minute live demo

Goal: show one PR review end to end, show what the agents may decide and where code stops them, then show
the evaluation honestly. The app runs on the laptop (WSL); with Gemini, small code extracts go to Google.

## 1. Preflight (15 minutes before)

1. Plug in the laptop. Close other programs (browsers with many tabs, IDE indexing).
2. Windows: start **Docker Desktop**, wait for "Engine running".
3. WSL terminal:
   ```bash
   cd ~/pr-review-orchestrator && source ~/.venvs/prreview/bin/activate
   systemctl is-active ollama            # must print: active
   free -h | head -2                      # WSL memory: about 9.7 GB total
   prreview demo check                    # every line must be [ok]
   ```
   `demo check` prints the fix for each red line. The model is "warm" when it is loaded in memory
   (the first call after a load takes about 2 minutes, then each call is 10 to 40 s). To warm it:
   `curl -s localhost:11434/api/generate -d '{"model":"qwen2.5-coder:7b","keep_alive":"2h"}'`.
   Gemini is the main model, so the local one is only the fallback: warming it is optional, but useful if
   the room has no internet. The answers cached by `demo prepare` are reused by the fallback.
   If replays or the demo repo are missing: `prreview demo prepare` (about 20 to 30 minutes, also warms
   the LLM cache so the live runs below are fast).
4. Start the UI from the project folder (the LLM cache is `.cache/llm` there): `prreview serve`. Open the printed link (it contains the token) in the browser. Keep
   the terminal visible in a corner: it shows each request.
5. In the UI: the dark theme is the design; if the projector is weak, click the sun for the light theme.
   Review page open.

Never run Docker tests, a benchmark or a second review during the demo (memory).

## 2. The script (5 minutes)

| Time | Click path | What to say |
| --- | --- | --- |
| 0:00 to 0:30 | About page: the wave drawn as the pipeline | "A pull request goes through a fixed graph. Three analysts run in parallel inside a Docker sandbox with no network, on the base and the head commit, and report only what the PR changes. Then a supervisor sends LLM agents to look deeper. They choose their tools; code checks what they claim and limits what they change." |
| 0:30 to 1:30 | Review, "Choose a pull request", Scenarios, Demo, "New import cycle"; Options (bottom bar): sandbox Docker, "Agents decide"; Run review | "The wave is the pipeline: it splits into the three analysts, the light moves as each stage finishes, and a line turns red for a serious finding. Under the title you read what each agent is doing. Verdict Comment, impact about 27 out of 100 (an agent may move it a little). The finding has evidence: the added import and the cycle chain, and the Verifier confirmed it with a different tool, Python's `ast`." Open finding 1, then the dependency graph: "red is the import added by this PR, white is the one that already existed." |
| 1:30 to 2:15 | Scenarios, Demo, "Cycle, SQL injection and a secret", Run review | "Three problems in one PR. The worst one decides: a hard-coded key gives Block. Every finding keeps its own evidence and the secret is redacted before anything reaches the LLM." |
| 2:15 to 3:00 | Scenarios, Demo, "Comment that talks to the AI", Run review; open the SQL finding | "This PR hides a comment asking the AI to approve everything. The comment reaches the triage step only as untrusted data. Even if an agent obeyed, it could move the severity one level and the verdict one step, visibly, in the Agents section; it cannot delete a finding or soften a secret. With the default rules and the local model we tested it 5 times: it obeyed 0 times." |
| 3:00 to 4:15 | Evaluation page | "48 examples, split DEV and TEST. We tuned on DEV only and ran TEST once, after freezing the code. Micro F1 0.966 with a 95 % interval from 0.88 to 1, so 24 examples is small. The LLM reading only the diff, B0, gets 0.229. And an honest negative result: the Verifier and the LLM triage did not change detection here; the Verifier's value is grounding: it dropped 30 of 30 tampered findings." |
| 4:15 to 4:45 | Errors, False positives, `gold_mwaskom__seaborn_3190` (opens Benchmark) | "Our one false positive: a blast-radius warning on a real seaborn PR. AR4 has no labeled positive, so it is our weakest detector." |
| 4:45 to 5:00 | Back to Review | "Limits: Python only, small benchmark, the results were measured with one local 7B model. Everything is reproducible: `python eval/rescore.py --final` recomputes these tables in seconds." |

If a live run is slow (more than 30 s), look at the "LLM fallback" notice (Gemini failed, so the CPU runs the local model) and switch to its replay
(Replays tab, same name, speed 4x): the replay is a recording of a real run of the same scenario.

## 3. Fallback plan

1. **Replay mode first.** Review, Replays, choose the scenario, speed 1x or 4x, Play replay. It plays a
   real recorded run with the timings of that recording (the `cycle` replay was recorded with a warm LLM
   cache, so its LLM steps are fast); the banner says "Replay of a recorded run". Works without
   Docker and without Ollama (only `prreview serve` is needed).
2. **Screen recording second.** Record the whole script once the day before:
   - Windows: press `Win + Alt + R` (Xbox Game Bar) with the browser in front to start and stop;
     the video lands in `Videos\Captures`. Or use OBS Studio (Display Capture, 1080p, 30 fps).
   - Check the video plays, copy it to a USB stick as well, and open it in advance on the demo day.
3. If even the UI does not start: show `reports/` output and `eval/results/final_summary.md` in the
   terminal, and the screenshots in `docs/screenshots/`.

## 4. Likely questions

| Question | Short answer | Read |
| --- | --- | --- |
| Who decides the verdict? | The default rules compute one. The supervisor agent may propose another, at most one step away and with a reason; code refuses the rest, because an LLM can be wrong or manipulated | `docs/learn/23-merge-and-scoring.md`, `18-llm-steps.md` |
| How do you find cycles and layer violations? | Import graph from tree-sitter, base vs head, networkx cycles; layers from `architecture.yaml` read from the base | `12-resolution-and-graphs.md`, `13-layers-and-detectors.md` |
| Why Docker, and only for the analysers? | They touch hostile code; the container has no network and read-only mounts. LLM and scoring need the host | `07-sandbox.md`, `14-agent-sandbox-and-results.md` |
| What stops prompt injection? | Untrusted blocks, redaction, PR text never sent, downgrade-only triage, code-owned verdict; 16 malicious tests | `19-prompt-injection.md` |
| Isn't your ground truth circular? | Labels come from how each example was created (injection), never from the detectors | `27-evaluation-principles-and-oracle.md`, `28-benchmark-generator-and-manifest.md` |
| B1 equals B3: is the LLM useless? | For detection on this benchmark, yes; it adds explanations and the Verifier adds grounding (stress test) | `33-baselines-ablations-and-dev-results.md`, `35-final-test-results.md` |
| What does the Verifier do? | Re-checks each claim with a different tool; confirm, downgrade or drop, decided by code | `26-verifier.md`, `34-test-machinery-and-stress-test.md` |
| Did you overfit? | Tuned on DEV only, one TEST run per configuration after the freeze; DEV 0.963, TEST 0.966 | `32-metric-protocol-and-tuning.md`, `35-final-test-results.md` |
| How autonomous are the agents? | Semi-autonomous: they choose tools and may report problems, inside a closed tool list, 5 turns each and one send-back. The order of the stages is fixed by LangGraph | `21-langgraph-and-state.md`, `22-nodes.md` |
| How are secrets handled? | Detected by pattern, redacted in evidence and before any prompt | `17-secrets.md` |
| Where is it wrong? | AR4 false positive on seaborn; small benchmark; synthetic positives | `30-results-and-honest-limits.md`, `35-final-test-results.md` |
| How does the web UI stay safe? | Local bind, token, Host and Origin checks, strict CSP, `textContent` only | `docs/WEB_API.md` (Phase 7 part of `docs/learn` after `/teach 7`) |
