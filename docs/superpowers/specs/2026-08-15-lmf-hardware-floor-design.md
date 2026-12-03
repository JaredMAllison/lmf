# LMF Hardware Floor — Reference Instance Design

**Date:** 2026-08-15
**Status:** design, approved in session; not yet executed
**Author:** Claude von Marlin (drafted) · Jared (decisions)
**Instrument:** Steam Deck, `10.0.0.68`

---

## Context

LMF declares itself *"an open framework for self-hosted cognitive prosthetics"* whose framework *"must deploy without Jared — operators onboard themselves."*

It has **trust tiers** (Solo / Vouched / Validated) and **stability tiers** (Experimental / Tested / Stable). It has **no hardware tier.**

That gap is load-bearing. A feature can be marked `Stable` because it runs on Jared's RTX 3070 and be unusable on the hardware a real onboarding operator owns. Nothing in the spec catches this, and nothing can, because **every machine in the reference deployment is bespoke** — Gretchen, Bazza, Ivy, and Phobos are one-offs whose results generalise to nobody.

`packaged-exobrain-product` has been mothballed since Rupture 04 in part because there was no way to test the floor.

### Why a Steam Deck

Not because it is good hardware. Because it is **known** hardware:

- fixed, publicly documented spec that does not vary by SKU beyond LCD/OLED
- a public, stable used price around $400
- widely owned, so findings are checkable by other people
- roughly equivalent to a low-budget PC in CPU, memory, and the total absence of CUDA

A result measured on a Steam Deck generalises. A result measured on Gretchen does not. **That is the entire reason this device was selected**, and it is the only property that matters for this work.

### Operator framing, verbatim (2026-08-15)

> "Id also like to use the inferrence capability to investigate AI, and Prosthetics. I think a talker isnt appropriate, but a steamdeck is a good device to 'See what is possible' Its a known box with a known pricepoint that equates to a low budget PC."

---

## What this is not

Stated first, because the failure mode of this project is scope drift into infrastructure.

- **Not a host deployment.** The Deck holds nothing the prosthetic depends on. Operator ruling: *research first, host later* — the host decision gets made on evidence produced here, not before it.
- **Not in the critical path.** Nothing degrades when the Deck is off.
- **Not a conversational assistant.** Settled before design began: 16 GB unified memory caps usable models at ~8B, ~13B marginal. That is a hardware ceiling, not a tuning problem. The Deck **matches what Gretchen already serves** (`qwen2.5:3b`) and **cannot reach what was specced for Bazza** (`qwen2.5:14b` Q3_K_M). It relocates inference; it does not upgrade it.
- **Never authors into a live vault.** Per `feedback_exobrain_output_is_a_claim`, the vault has no neutral tier and format launders its authors' priors. A weak model producing confident synthesis is worse than no model.
- **Not a throughput study.** tok/s is collected as a byproduct. It is the least interesting data available here and does not predict whether the prosthetic works.

---

## Methodology — finding classification

**This is the decision the whole exercise depends on.** Every finding is tagged at capture time:

| Tag | Meaning | Generalises to a $400 PC? |
|---|---|---|
| `floor` | Would hit any low-budget box — memory ceiling, no CUDA, weak single-thread, slow storage | **Yes. This is the payload.** |
| `steamos` | Immutable root, no default sudo password, Game Mode, Valve's update model | Only to SteamOS |
| `deck` | This specific hardware — 7" panel, controller, battery, form factor | No |

Without forced tagging the output is Steam Deck trivia rather than LMF doctrine. Most published Steam Deck AI material — including the April 2026 LocalAImaster guide that prompted this work — is overwhelmingly `steamos`, and the distinction is invisible unless imposed at capture time.

**Only `floor` findings may promote into the LMF hardware floor profile.**

---

## Prerequisite — the device is not serviceable yet

Witnessed from Gretchen, 2026-08-15:

| Check | Result |
|---|---|
| ICMP | responds at **1229 ms with 50% loss** on a local LAN |
| SSH `:22` | closed — SteamOS ships `sshd` disabled |
| all other probed ports | closed |
| ARP | `REACHABLE` — genuinely present |

The device **missed a `ping -W1` sweep of the entire /24** because its wake latency exceeds a one-second timeout. Any monitoring check with a short timeout will report this node down while it is up.

Root cause is power management, not networking. Tracked in `Marlin/Tasks/steamdeck-fixed-node-power-and-ssh.md`. **No measurement taken before a ping is boring can be trusted.**

---

## Part A — Deployment trial

Stand up a minimal LMF instance end to end. **Failures are the data**, not obstacles to route around.

Layers, in dependency order. Each scored *installs / runs / usable*, each failure tagged:

| # | Layer | Notes and expected risk |
|---|---|---|
| 1 | Reachability | Power settings, `sshd`, key from Gretchen. Prerequisite above. |
| 2 | Runtime — Ollama | Install to `~/.local/bin` with a **systemd user unit**. `OLLAMA_HOST=0.0.0.0`, **not** `127.0.0.1` — the published guide's unit binds localhost, which is the same defect currently breaking Bazza. |
| 3 | Vault | Snapshot, see below. |
| 4 | Surfacing engine | `marlin.py`. Expected to pass; it is file I/O on a timer. |
| 5 | Webhook | `:7832`. Expected to pass. |
| 6 | **Loom** | Rust/Tantivy indexing the real corpus on Zen 2. **Genuinely unknown, and the most likely first `floor` finding.** An empty vault would hide this entirely. |
| 7 | Orchestrator / vault assistant | Where inference quality starts to bind. |
| 8 | Cockpit | React via CDN, no build step — low risk. |

### Architectural fit worth recording

`marlin-adr-008` chose **systemd user services, no root required**. SteamOS's immutable root and absent sudo password *force* that same pattern. The Deck is the only host in the reference deployment whose OS enforces LMF's own deployment doctrine — which is itself evidence the doctrine is floor-appropriate.

Contrast with Bazza, which is broken **precisely because** Ollama runs natively on Windows outside any service manager, behind a portproxy that outlives the process it fronts. **On reliability the Deck beats Bazza while losing badly on compute.** That trade is the interesting result, not throughput.

### Stop condition

Declared now so this cannot become an infinite project:

> **The trial ends when three consecutive layers fail for `floor` reasons, or when all eight layers run.**

Either outcome is a result. An early stop is a *finding about the floor*, not a failure of the project.

---

## Vault snapshot

### Requirement

Operator, 2026-08-15:

> "vault content load is important. A spare vault produces hilucinations."

Correct, and it is stronger than an anti-hallucination argument: **an empty vault would hide the most likely `floor` finding in the trial.** Layer 6 is Loom indexing a real corpus. On a synthetic vault it indexes instantly and reports nothing. **Content load is the Loom test.**

A frozen snapshot is also the **experimental control** — if the vault drifted between runs, model comparisons would not be valid.

### Mechanism

```bash
git clone --no-hardlinks ~/Documents/Obsidian/Marlin marlin-snapshot
cd marlin-snapshot
git checkout <pinned-sha>
git remote remove origin
```

Git rather than a file copy, because it yields a reproducible snapshot carrying its own provenance, pinned to a recorded SHA.

**No write path back.** No Syncthing peer, no remote, nothing that reconciles. This preserves `feedback_dev_instance_isolation`, which exists because agents have already caused data-loss schisms across exactly this boundary. `Hardware/bazza.md` documents a live unpaused `sendreceive` peer with file versioning off as a standing hazard — **the research box must not become a second Bazza.**

Known gap: `~/Documents/vault/` images and emails are outside git by design (ADR-010), so a clone excludes them. Acceptable, and arguably preferable — smaller, no binaries.

### Scope and custody

**Decision: full clone; the Deck is treated as a sensitive device.**

The clone carries health logs, BP series, dental pain records, a second operator's advocacy notes, financial tasks, and `People/` notes about members of the household.

The consequence is precise and worth stating exactly:

> **Breaking the Deck remains fine. Losing custody of it does not.**

The clone is disposable — wipe and re-clone costs nothing, so the "break it freely" research posture survives intact. The **device** is what stops being disposable. The discipline is *custody*, not stability:

- never lent, never demoed, never sold or reimaged for another person without a wipe
- SteamOS has no standard full-disk encryption; encrypt the clone specifically (LUKS on the SD card holding it, or `gocryptfs` over that directory) rather than fighting the OS
- if the Deck is ever wanted as an LMF demo box, a redacted variant is built then — that decision is deferred, not made here

---

## Part B — Inference scoring

Run LMF's two **confirmed** Ariel acceptance criteria:

1. **Intent inference** — given session material, does the model add to the inbox *without being asked*?
2. **Residue reconstruction** — does it ask clarifying questions and produce structured content from an unstructured remainder?

These are agentic reasoning tasks, not chat. Small models fail hardest at exactly this — multi-step tool use and inferring unstated intent — so the expected result is failure. **The measurement is how far below the bar, and where the bar is first cleared.**

| Model | Size (Q4) | Role |
|---|---|---|
| `qwen2.5:3b` | ~1.9 GB | **Control** — what Gretchen actually serves today |
| `llama3.2:3b` | ~2.0 GB | 3B comparison |
| `phi3:mini` (3.8B) | ~2.2 GB | Trained for tool use and structured output |
| `mistral:7b` | ~4.1 GB | First plausible reasoning tier |
| `llama3.1:8b` | ~4.7 GB | Practical ceiling at 16 GB |

**The control is the point.** Deck results are only meaningful relative to what the operator is already living with. An absolute score answers nothing.

### Honesty rules

Scores are subjective judgments made by an assistant about assistant output. Per `feedback_exobrain_output_is_a_claim` and `feedback_highlight_data_source`:

- every score is recorded as a **claim**, attributed, never as a measurement
- prompts and **raw model outputs are preserved verbatim** so any score is auditable
- witnessed and attested are marked separately
- gaps are flagged, not smoothed

---

## Deliverables

1. **LMF hardware floor profile** — a declared minimum spec, built only from `floor`-tagged findings.
2. **LMF ADR** — establishing the hardware tier alongside the existing trust and stability tiers, and defining how a feature declares floor-capability.
3. **Tagged findings note** — every result with its `floor` / `steamos` / `deck` tag and evidence.
4. **`Marlin/Hardware/steamdeck.md`** — unknowns table closed with witnessed values (model, storage, SteamOS version, dock state).

---

## Open questions

Carried deliberately rather than guessed:

- **Which Deck model** — LCD or OLED, storage size, current SteamOS version. All unknown; closing this is step 7 of the prerequisite task.
- **Whether Loom builds at all** on Zen 2 under SteamOS, and how long a full index of the real corpus takes. The single largest unknown in the trial.
- **Whether a dock with wired ethernet exists.** Handheld WiFi is the weak link even with power-save disabled; `insight_reliability_floor` applies if this ever becomes a host.
- **Inference backend** — stock Ollama vs. Vulkan `llama.cpp`. Deliberately *not* decided here. The ROCm/`gfx1033` situation is attested, not verified, and deciding now would be designing on guesses.

### Attested, not witnessed

Nothing below has been confirmed on the device. Sourced from the April 2026 LocalAImaster guide, which is course-marketing content with single-source benchmarks from one OLED unit, and which contradicts itself twice (its Quick Start pipes an installer into `/usr/local/bin`, the path its own later section says gets wiped; its Open WebUI section runs `steamos-readonly disable` against its own recommendation).

- SteamOS 3 immutable root; `steamos-readonly disable` reverted by updates; `~/.local/bin` + Distrobox are the durable paths
- ROCm unsupported on Van Gogh (`gfx1033`); Vulkan compute gives ~5–15% over pure CPU
- 16 GB LPDDR5 shared CPU/GPU, ~88 GB/s, ~11–12 GB usable for a model
- Inference is bandwidth-bound, so TDP above ~12 W gives diminishing returns
- Reported throughput: `phi3:mini` 22.4 tok/s · `llama3.2:3b` 19.8 · `mistral:7b` 11.2 · `llama3.1:8b` 9.7 · 13B Q3 5.1
- Memory-compaction stalls every ~30 s, mitigated via `vm.compaction_proactiveness`

**Reproducing these numbers on the actual device is a Part A deliverable, not an assumption.**
