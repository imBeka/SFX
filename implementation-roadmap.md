# Auto-SFX Telegram Bot — Implementation Roadmap

## Context

We are building (greenfield — working dir is empty) the system described in the Notion spec *"Auto-SFX Telegram Bot — Technical Spec & Architecture."* Users send a video to a Telegram bot; the system detects on-screen events (clicks, text appearing, scene transitions, UI interactions), maps each to a sound effect, overlays them at frame-accurate timestamps with FFmpeg, and returns a re-mixed video (combined, or video + audio stem). Stack: Python + aiogram + OpenCV + PySceneDetect + RapidOCR + FFmpeg + Redis worker queue + self-hosted Telegram Bot API server, with a swappable vision-model provider (Gemini 2.5 Flash) and a tiered SFX provider abstraction (local pack → ElevenLabs → Epidemic → Freesound).

This document is an **execution roadmap only** — dependency analysis, phase sequencing, parallelization, critical path, and risk reduction. No code.

### Decisions locked with stakeholder (override the spec where noted)

| # | Question | Decision | Roadmap impact |
|---|----------|----------|----------------|
| 1 | Preview vs. automatic | **Auto for MVP, HITL later** | Stateful preview UI deferred to Phase 7; MVP bot is request→result. |
| 2 | Input type | **General video from start** | ⚠️ Breaks cursor-based click detection (spec §4.1). MVP deterministic core = **scene transitions + text-appearance**; cursor/click = conditional best-effort module that self-activates only when a cursor sprite is detected. |
| 3 | SFX tiers at MVP | **Local pack only** | Freesound/ElevenLabs/Epidemic providers deferred to Phases 6/8. Provider *interface* still frozen in Phase 0. |
| 4 | Input limits | **≤~2 min, ≤1080p** | Bounds compute/VLM cost. Note: a 2-min 1080p clip easily exceeds the cloud Bot API's 20 MB download cap → self-hosted Bot API is required **even for MVP** (see correction C1). |

### Critical corrections to the spec's own §13 roadmap

- **C1 — Don't build transport twice.** Spec §13 ships MVP on cloud Bot API (20 MB download cap), then swaps to self-hosted in Phase 2. With ≤2-min 1080p inputs the cloud cap is already unworkable, so the cloud path is pure throwaway. **Correction: self-host the Bot API server from day one.** Eliminates a guaranteed rework cycle.
- **C2 — Spec Phase 2 violates single-ownership.** It bundles four unrelated workstreams (self-host transport + Redis queue + typing/OCR + UI/VLM detection). **Correction: split infrastructure from detection** — transport/queue/storage is its own phase (Phase 1) that lands before any detection.
- **C3 — The Event schema is the system linchpin and is never defined in the spec.** Every component (detection, mapping, render, VLM, preview) reads/writes it. **Correction: freeze it first (Phase 0)** so the three heavy workstreams can build against it in parallel without churn.
- **C4 — Cursor/click is no longer a safe MVP backbone** (decision #2). **Correction: re-anchor the deterministic MVP on transitions + text**, which are reliable on arbitrary video.
- **C5 — Licensing + provenance must live in the data model from Phase 0**, not be bolted on later (Freesound CC attribution, Epidemic per-output license). Retro-fitting provenance after render is built is expensive.
- **C6 — No quality bar is defined.** "Frame-accurate" is asserted with no measurable target. **Correction: adopt explicit acceptance metrics** (timestamp within ±1 frame of ground truth; transition recall ≥0.9 on a labeled fixture set) so each phase is objectively verifiable.

---

## 1. Executive Summary

**System complexity: High.** It is a distributed, async media-processing pipeline (not a CRUD app) combining real-time bot UX, a job queue, large-file transport, frame-accurate computer vision, an external LLM call path, licensed-asset sourcing, and deterministic FFmpeg rendering — each with its own failure modes. The dominant technical risk is **timestamp accuracy under variable-frame-rate (VFR) input**; the dominant product risk is **detection precision on general (non-screen-recording) video**.

**Major subsystems (6):**
1. **Transport & I/O** — self-hosted Telegram Bot API server, download/upload, size/duration validation, storage (MinIO/S3) + TTL.
2. **Orchestration** — Redis queue, worker(s), job/state model, progress, retries/idempotency, concurrency caps.
3. **Detection** — classical CV (frame diff, PySceneDetect, OCR, conditional cursor tracking) → candidate events; selective VLM classifier for semantic events.
4. **Mapping** — declarative, versioned event→SFX profile config.
5. **SFX sourcing** — provider abstraction over local pack / ElevenLabs / Epidemic / Freesound.
6. **Render & delivery** — FFmpeg `adelay`+`amix` filtergraph, multi-output (combined / full-mix / SFX stem), mux, deliver.

**Primary risks:** VFR/timestamp drift (deepest technical risk → resolve in Phase 1/2 foundation); CV false positives on general video (mitigate with confidence thresholds, selective VLM, and Phase 7 preview); VLM cost blow-up (selective calls + caching + routing); Epidemic being a business-development dependency (isolate behind interface); large-file transport (self-host + link fallback); licensing hygiene (provenance in the data model from day 0).

**Recommended implementation order:** Freeze contracts (P0) → build three independent workstreams in parallel — Transport/Orchestration (P1), Detection (P2), Mapping+Render+SFX (P3) — → converge into a shippable MVP (P4) → extend along frozen seams without rework: semantic VLM detection (P5), generative SFX + themes + mastering (P6), HITL preview (P7), scale/partnerships (P8).

---

## 2. Dependency Analysis

### 2.1 Dependency tree

```
Phase 0: Foundations & Frozen Contracts   [CRITICAL-PATH START — gates everything]
 ├─ Config & secrets management
 ├─ Event schema (type, x, y, frame_idx, pts, confidence, modifiers, source)   ← linchpin contract (C3)
 ├─ SFX provider interface (search → fetch/generate → license metadata)        ← (C5)
 ├─ Vision provider interface (classify(frame, window) → label, confidence)
 ├─ Event→SFX mapping config schema (versioned, profile-keyed)
 ├─ Job/state model + status enum + provenance/license fields                  ← (C5)
 ├─ Logging / metrics / error taxonomy
 └─ Docker-compose dev env (Redis, MinIO, Bot API server) + fixtures
        │
        ├──────────────► Phase 1: Transport & Media Backbone   (needs: job model, config, compose)
        │                 ├─ Self-hosted Telegram Bot API server (C1)
        │                 ├─ Bot gateway (validate type/size/duration, ack)
        │                 ├─ Download → store (MinIO) + TTL cleanup
        │                 ├─ ffprobe (fps/VFR/res/duration) + ffmpeg normalize→CFR
        │                 ├─ Redis queue + worker skeleton (stub job) + progress msgs
        │                 └─ Concurrency cap + per-user rate limit + retry/dead-letter
        │
        ├──────────────► Phase 2: Deterministic Detection Engine   (needs: Event schema + sample media)
        │                 ├─ Timestamp/PTS resolver + VFR handling (FrameTimecode)   ← deepest risk
        │                 ├─ PySceneDetect transitions (cut/fade/adaptive)   ← reliable on general video
        │                 ├─ Frame-diff + connected-components + OCR text-appearance
        │                 └─ Conditional cursor/click module (auto-off when no cursor)  ← (C4)
        │
        └──────────────► Phase 3: SFX Mapping & Render Engine   (needs: Event + SFX + mapping contracts)
                          ├─ Local curated SFX pack + LocalProvider (impl of SFX interface)
                          ├─ Mapping engine (resolve event→sound via active profile)
                          └─ FFmpeg render: adelay+amix, multi-output, mux (-c:v copy)

   Phase 1 ┐
   Phase 2 ├──► Phase 4: MVP Integration & Delivery   (wires 1+2+3; export inline keyboard; SHIPPABLE)
   Phase 3 ┘
        │
        ├──► Phase 5: Semantic Detection (Selective VLM)   (needs: P2 candidates + Vision interface)
        │      ├─ GeminiProvider (impl of Vision interface)
        │      ├─ UI-interaction detection (modal/notification/hover) via diff→VLM
        │      ├─ Typing-vs-paste refinement; before/after frame window
        │      └─ Caching of repeated UI patterns + batching + cost routing
        │
        ├──► Phase 6: Generative SFX, Themes & Mastering   (needs: P3 SFX interface + render)
        │      ├─ ElevenLabsProvider (Text-to-SFX) + user-described sounds
        │      ├─ Sound themes/profiles (Minimal / Game-y / ASMR)
        │      └─ Ducking / sidechain compression / loudness normalization
        │
        ├──► Phase 7: HITL Preview/Edit   (needs: P4 end-to-end + Event schema)
        │      └─ Stateful bot flow: preview events → approve/adjust → render
        │
        └──► Phase 8: Scale & Partnerships   (business-gated, mostly independent)
               ├─ Epidemic Sound Partner API provider (gated on partnership)
               ├─ Self-hosted Qwen2.5-VL + smart routing (simple→Qwen, ambiguous→Gemini)
               ├─ Freesound provider + per-output license tracking + free tier
               └─ Per-user tiers + >2 GB link-fallback delivery
```

### 2.2 Dependency classes

- **Core infrastructure deps:** config/secrets, Docker-compose env, job/state model, logging — all in **P0**; consumed by everything.
- **Service deps:** Redis queue + worker (P1) underpins all async processing; bot gateway (P1) is the only ingress/egress.
- **Data deps:** the **Event schema** (P0) is read/written by P2, P3, P5, P7; the **mapping config** (P0 schema, P3 content) by P3 and P5; **job/provenance model** (P0) by P1, P3, P8.
- **External integration deps:** Telegram Bot API server (P1); Gemini (P5); ElevenLabs (P6); Epidemic/Freesound/Qwen (P8). All sit behind P0 interfaces so none is a structural blocker.
- **Buildable in parallel:** P1, P2, P3 (after P0); then P5, P6, P7, P8 (after P4). See §5.

---

## 3. Recommended Architecture Sequence

1. **Resolve all cross-cutting decisions in P0** — schemas, interfaces, error taxonomy, provenance fields. Nothing downstream should be able to force a contract change. This is the single highest-leverage rework-avoidance step.
2. **Fan out into three independent workstreams (P1/P2/P3)** that each compile and test against frozen contracts + fixtures — no live cross-dependencies. Ideal for parallel AI-agent execution.
3. **Converge once (P4)** into a shippable, demonstrable MVP. MVP = P0–P4.
4. **Extend along seams (P5–P8)** — every later feature is additive behind an existing interface (new event types are config, new SFX sources are providers, preview is a new bot state). No phase reopens a prior phase's code as its primary work.

---

## 4. Detailed Phase Breakdown

### Phase 0 — Foundations & Frozen Contracts
**Goal:** A running dev environment and a set of frozen, test-backed contracts that let three workstreams proceed without coordinating.
**Why now:** Resolves every multi-component architecture decision up front (constraint: resolve cross-cutting decisions as early as possible). The Event schema and provider interfaces are the seams the whole plan relies on; freezing them is what makes parallelism safe and rework rare.
**Scope:**
- Repo scaffold, dependency/lockfile, lint/test/CI baseline.
- **Event schema** (typed model + JSON schema + validators): `{event_type, modifiers, x, y, frame_idx, pts_ms, confidence, detector_source, sfx_resolution?}`.
- **SFX provider interface**: `resolve(event, profile) -> {audio_ref, license{source, terms, attribution}}`.
- **Vision provider interface**: `classify(frame, before_after_window, prompt) -> {label, confidence}`.
- **Mapping config schema**: versioned, profile-keyed (event_type + modifiers → SFX category/id).
- **Job/state model**: status enum, input/output refs, **provenance + per-output license list**, error fields.
- Error taxonomy, structured logging, metrics hooks.
- `docker-compose` dev env (Redis, MinIO, self-hosted Bot API server) + a **fixture media set** (CFR + VFR samples, with/without cursor) and **golden event files**.
**Out of scope:** Any detection logic; any FFmpeg rendering; any real provider implementation; any bot handlers beyond a health check.
**Prerequisites:** None.
**Implementation tasks:** (1) scaffold + CI; (2) define + test Event schema; (3) define provider/mapping/job interfaces; (4) logging/metrics/error taxonomy; (5) compose env + fixtures + golden files.
**Acceptance criteria:** `docker-compose up` brings up Redis + MinIO + Bot API server; schema validators pass on fixtures and reject malformed events; interfaces import with stub implementations; CI green.
**Risks:** Under-specified Event schema forces later churn → mitigate by deriving fields directly from P2 detector outputs, P3 render needs, and P5 VLM I/O before freezing. Over-engineering interfaces → keep them minimal but complete.
**Complexity:** Medium.

### Phase 1 — Transport & Media Backbone
**Goal:** A video sent to the bot is validated, downloaded, stored, probed, normalized to CFR, run through a stub worker job with live progress, and a placeholder result returned — the full async loop minus detection/render.
**Why now:** Independent of detection/render; only needs P0's job model + compose env. Going straight to self-hosted Bot API (C1) avoids the spec's throwaway cloud path. Establishes the queue/worker substrate everything else runs on.
**Scope:** Self-hosted Bot API server wired in; aiogram gateway with type/size/duration validation + friendly rejection; download→MinIO + TTL; `ffprobe` probe (fps/VFR/res/duration); `ffmpeg` normalize→CFR (retain original for final mux); Redis queue + worker skeleton (stub job) + progress messages; **concurrency cap, per-user rate limit, retry + dead-letter**.
**Out of scope:** Any event detection; any SFX/render; export-format keyboard (P4); HITL (P7).
**Prerequisites:** P0.
**Implementation tasks:** (1) Bot API server + bot auth; (2) ingress validation + ack; (3) download + store + TTL; (4) probe + normalize-to-CFR; (5) queue + worker skeleton + progress; (6) concurrency/rate-limit/retry/dead-letter.
**Acceptance criteria:** A ≤2-min 1080p video round-trips: validated → downloaded → stored → normalized (CFR verified via ffprobe) → stub job runs with progress → placeholder file delivered; oversized/wrong-type inputs get a friendly error; jobs survive a worker restart (retry/dead-letter works).
**Risks:** Self-hosted Bot API operational complexity (TLS/webhook) → containerize and document; VFR mis-probe → unit-test probe against VFR fixtures.
**Complexity:** Medium-High.

### Phase 2 — Deterministic Detection Engine
**Goal:** Given a normalized video, emit a list of Event-schema-conforming candidate events with frame-accurate timestamps, covering scene transitions + text-appearance, plus conditional best-effort clicks.
**Why now:** The deepest, riskiest workstream (timestamp accuracy/VFR) — start it as early as possible (it is the spine of the critical path). Depends only on the Event schema + fixtures, so it runs in parallel with P1/P3.
**Scope:**
- **Timestamp/PTS resolver** with explicit VFR handling (mirror PySceneDetect `FrameTimecode`).
- **PySceneDetect** transitions (`ContentDetector`/`ThresholdDetector`/`AdaptiveDetector`) — the most reliable signal on general video.
- **Frame-diff + connected-components + OCR (RapidOCR) on changed regions** → text-appearance (typing-vs-paste heuristic stub; full refinement in P5).
- **Conditional cursor/click module** (C4): template-match cursor sprites; **auto-disable when no cursor is detected**, so general video degrades gracefully instead of emitting garbage clicks.
- Per-detector confidence scoring.
**Out of scope:** Any VLM call (P5); semantic UI-interaction events (P5); SFX/render; bot integration.
**Prerequisites:** P0 (Event schema + fixtures).
**Implementation tasks:** (1) PTS/VFR resolver + tests; (2) PySceneDetect transitions; (3) frame-diff + OCR text-appearance; (4) conditional cursor/click with presence gate; (5) confidence scoring + emit to Event schema.
**Acceptance criteria:** On golden fixtures: transition recall ≥0.9; every emitted event's `pts_ms` within **±1 frame** of ground truth on both CFR and VFR inputs; cursor module emits **zero** click events on cursor-free fixtures (graceful degradation verified) and detects clicks on screen-recording fixtures.
**Risks:** False positives on general video → confidence thresholds + defer ambiguous to P5/P7; VFR drift → covered by ±1-frame acceptance gate; OCR cost/noise → run only on diff-flagged regions.
**Complexity:** High.

### Phase 3 — SFX Mapping & Render Engine
**Goal:** Given a list of Event-schema events + a mapping profile, produce the requested outputs (combined / full-mix / SFX-only stem) with each SFX landing at its event timestamp, in one filtergraph pass.
**Why now:** Independent of detection — consumes the Event schema, so it builds against synthetic/golden event lists in parallel with P1/P2. Depends only on P0's SFX + mapping + Event contracts.
**Scope:** Curated local SFX pack + `LocalProvider`; mapping engine (event+modifiers → sound via active profile, with license metadata attached); FFmpeg render — `adelay` (s→int ms per channel, snapped to PTS grid) + `amix`, multi-output from one filtergraph, mux with `-c:v copy`; output provenance/license recorded on the job (C5).
**Out of scope:** Generative/remote SFX providers (P6); ducking/mastering (P6); themes beyond one default profile (P6); VLM event types (resolved generically via mapping when they arrive).
**Prerequisites:** P0 (Event + SFX + mapping schemas).
**Implementation tasks:** (1) curate local pack + `LocalProvider`; (2) default mapping profile + resolver; (3) FFmpeg filtergraph (adelay+amix, ms conversion, PTS snap); (4) multi-output + mux; (5) attach license/provenance to outputs.
**Acceptance criteria:** Given a golden event list, all three output variants render in one pass; measured SFX onset within ±1 frame of each event `pts_ms`; video stream bit-identical to source (`-c:v copy`); each output carries a license manifest.
**Risks:** Audio/video desync at mux → validate durations, snap to PTS grid; `amix` level summing/clipping → normalize/limit (full mastering deferred to P6).
**Complexity:** Medium-High.

### Phase 4 — MVP Integration & Delivery
**Goal:** First shippable end-to-end product: real video in via Telegram → deterministic events → local-pack SFX → re-mixed video out, with the export-format choice.
**Why now:** The single convergence point; everything it needs (P1/P2/P3) is done and independently tested.
**Scope:** Wire worker pipeline P1→P2→P3; post-process **inline keyboard** (Combined · Video+full-mix · Video+SFX stem); deliver via bot; temp cleanup; end-to-end metrics/logging; user-facing error paths.
**Out of scope:** VLM (P5); generative SFX/themes/mastering (P6); HITL (P7); external libraries/tiers (P8).
**Prerequisites:** P1, P2, P3.
**Implementation tasks:** (1) compose pipeline stages in worker; (2) export keyboard + per-choice delivery; (3) cleanup + final metrics; (4) end-to-end test on real recordings.
**Acceptance criteria:** A real ≤2-min video produces a delivered SFX video; all three export choices work; failures yield a friendly message + clean state; end-to-end p95 latency within an agreed budget; **MVP demo passes**.
**Risks:** Integration-surface bugs → mitigated because each stage was contract-tested in isolation; latency → measure and tune worker concurrency.
**Complexity:** Medium.

### Phase 5 — Semantic Detection (Selective VLM)
**Goal:** Add semantic UI events (modal/notification/hover) and typing/paste refinement by routing only ambiguous candidates to a VLM, expanding coverage without per-frame cost.
**Why now:** Pure extension of P2's candidate stream behind the P0 Vision interface; needs MVP (P4) to exercise it end-to-end. New event types flow through P3's render with **zero render changes** (mapping is config) — the payoff of C3.
**Scope:** `GeminiProvider`; UI-interaction candidate detection (diff→VLM with before/after window); typing-vs-paste refinement; caching of repeated UI patterns; batching; cost routing + metrics; confidence-gated acceptance.
**Out of scope:** Self-hosted Qwen routing (P8); HITL (P7); new SFX sources (P6).
**Prerequisites:** P4 (and P2 candidates, P0 Vision interface).
**Implementation tasks:** (1) GeminiProvider; (2) UI-event candidate detector; (3) typing refinement; (4) cache + batch + routing; (5) accuracy eval on labeled set.
**Acceptance criteria:** VLM invoked only on candidates (call count ≪ frames; metric reported); UI-event precision/recall meets agreed bar on labeled set; cache cuts repeat-pattern calls measurably; new event types render via existing mapping with no P3 code change.
**Risks:** Cost blow-up → selective + cache + batch + cap; latency added to pipeline → cap candidate count, parallelize calls.
**Complexity:** Medium-High.

### Phase 6 — Generative SFX, Themes & Mastering
**Goal:** Novel/user-described sounds, selectable sound themes, and polished audio (ducking/mastering).
**Why now:** Additive behind P3's SFX interface + render; independent of detection work.
**Scope:** `ElevenLabsProvider` (Text-to-SFX) + user-described prompt flow; theme/profile selection (Minimal/Game-y/ASMR); sidechain ducking + loudness normalization in the filtergraph.
**Out of scope:** Epidemic/Freesound (P8); HITL (P7).
**Prerequisites:** P3 (SFX interface + render), P4.
**Implementation tasks:** (1) ElevenLabsProvider + credit/error handling; (2) user-described sound flow; (3) theme profiles; (4) ducking/mastering filter stage.
**Acceptance criteria:** A user-described prompt yields a generated SFX placed correctly; switching themes changes mapping output; ducked mix passes a loudness/clip check.
**Risks:** Generation latency/cost → cache by prompt, cap per job; theme sprawl → keep profiles as config.
**Complexity:** Medium.

### Phase 7 — Human-in-the-Loop Preview/Edit
**Goal:** Let users preview detected events and approve/adjust before final render (deferred from MVP per decision #1).
**Why now:** Needs a working end-to-end pipeline (P4) to preview; a new stateful bot flow, not a change to detection/render internals.
**Scope:** Stateful bot conversation: present events (timeline/summary) → add/remove/retime/remap → confirm → render the approved set. Doubles as the primary mitigation for CV false positives on general video.
**Out of scope:** New detectors or SFX sources.
**Prerequisites:** P4 (Event schema + render).
**Implementation tasks:** (1) preview presentation; (2) edit actions on the event list; (3) state machine + persistence; (4) render-from-approved-set.
**Acceptance criteria:** A user can remove/retime/remap an event and the final render reflects exactly the approved set; state survives mid-edit timeouts.
**Risks:** State-machine complexity → persist job state in Redis, bound session TTL.
**Complexity:** Medium-High.

### Phase 8 — Scale & Partnerships
**Goal:** Large licensed library, cheaper vision at scale, free/paid tiers, and >2 GB delivery.
**Why now:** Each item is independent and externally gated (Epidemic needs a partnership agreement); none blocks earlier value.
**Scope:** `EpidemicProvider` (Partner API, search→download→license); self-hosted `Qwen2.5-VL` + smart routing (simple→Qwen, ambiguous→Gemini); `FreesoundProvider` + per-output license tracking + free tier; per-user tiers; >2 GB link-fallback delivery.
**Out of scope:** Anything blocking MVP.
**Prerequisites:** P4 (+ P5 for vision routing, P0 provider interfaces). Epidemic also gated on a signed partnership.
**Implementation tasks:** (1) Freesound provider + license tracking; (2) tier gating; (3) Qwen self-host + routing; (4) Epidemic provider (post-agreement); (5) link-fallback delivery.
**Acceptance criteria:** Each provider satisfies the SFX interface contract tests; routing reduces measured vision cost vs. Gemini-only; license manifest is complete per output; tiers enforce source access; >2 GB output delivers via link.
**Risks:** Epidemic timeline outside engineering control → fully isolated behind interface, never on the critical path; license tracking gaps → enforce provenance fields from P0.
**Complexity:** Medium (per item); externally gated.

---

## 5. Parallelization Matrix

| Component / Phase | Depends On | Can Run In Parallel With |
|---|---|---|
| P0 Foundations & Contracts | — | — (gate; nothing else starts) |
| P1 Transport & Backbone | P0 | **P2, P3** |
| P2 Deterministic Detection | P0 | **P1, P3** |
| P3 SFX Mapping & Render | P0 | **P1, P2** |
| P4 MVP Integration | P1, P2, P3 | — (convergence) |
| P5 Semantic VLM Detection | P4 (P2, P0-vision) | **P6, P7, P8** |
| P6 Generative SFX/Themes/Mastering | P4 (P3) | **P5, P7, P8** |
| P7 HITL Preview/Edit | P4 | **P5, P6, P8** |
| P8 Scale & Partnerships | P4 (+P5 for routing) | **P5, P6, P7** |

**Contracts that must be frozen before any parallel work (the freeze gate = P0):** Event schema; SFX provider interface; Vision provider interface; mapping config schema; job/state + provenance model.

**Where AI agents can work safely & independently:**
- After P0: **three agents** own P1, P2, P3 respectively — disjoint code areas, each tested against fixtures/golden files, zero shared mutable surface.
- After P4: **up to four agents** own P5, P6, P7, P8 — each extends a different seam (detection candidates / SFX providers / bot state / external providers).
- **Single-writer rule:** only P0 may edit the contracts; later phases consume them. Any required contract change is escalated, not made unilaterally — this is the guard against hidden coupling.

---

## 6. Critical Path Analysis

**Critical path:** `P0 → P2 → P4 → P5`

- **P0** gates all work; its duration is pure overhead on everything. Any slip here slips the entire project 1:1.
- **P2 (Deterministic Detection)** is the longest and riskiest of the three parallel workstreams (VFR/timestamp accuracy, CV tuning on general video). Because P1 and P3 run alongside it, **MVP readiness is bounded by P2**, not by P1 or P3. A delay in P1 or P3 has slack (it overlaps P2); a delay in **P2 directly delays P4**.
- **P4** is the sole convergence/integration point — it cannot start until P2 finishes, and it gates the first shippable release.
- **P5** continues the detection spine (semantic events) and is the deepest post-MVP extension; it defines time-to-full-feature.

**Which delays impact overall completion:**
- P0 slip → whole project slips 1:1 (highest leverage; keep P0 lean and decisive).
- P2 slip → MVP (P4) slips directly.
- P1 or P3 slip → impacts MVP **only if** it exceeds P2's duration (otherwise absorbed by overlap).
- P5/P6/P7/P8 slips → affect only their own feature, not MVP, and not each other (all parallel).

**Schedule-compression levers:** invest the strongest agent/most review in **P2** (esp. the VFR/timestamp resolver and the ±1-frame acceptance harness); keep **P0** tight and well-reviewed since it taxes everything; treat **P8/Epidemic** as strictly off-path (never let a partnership timeline gate engineering).

---

## 7. Self-Review Validation Report

Checked against all stated constraints. Issues found during review and how they were resolved:

- **[FIXED] Transport built twice (rework).** Spec's cloud-then-self-host path → corrected to self-hosted from day one (C1). No phase now discards another's output.
- **[FIXED] Overlapping ownership in spec Phase 2.** Infra + detection were bundled → split into P1 (infra) and P2 (detection); disjoint ownership (C2).
- **[FIXED] Hidden linchpin dependency.** Event schema was implicit and undefined → elevated to an explicit P0 deliverable that all consumers build against (C3). This converts a hidden dependency into an explicit frozen contract.
- **[FIXED] Invalidated assumption.** Cursor/click as MVP backbone fails on general video → re-anchored MVP on transitions+text; clicks made conditional/self-disabling (C4).
- **[FIXED] Late-bolted concern.** Licensing/provenance → moved into the P0 job/data model (C5), so render (P3) and providers (P8) populate it natively.
- **[FIXED] No verifiable bar.** Added measurable acceptance gates (±1 frame, ≥0.9 transition recall, graceful cursor degradation) so every phase ends testable (C6).

Final validation:

| Check | Result |
|---|---|
| No overlapping ownership | ✅ Each phase owns a disjoint code area; only P0 writes contracts. |
| No circular dependencies | ✅ DAG: P0→{P1,P2,P3}→P4→{P5,P6,P7,P8}. No back-edges. |
| No hidden dependencies | ✅ All consumers depend on explicit P0 contracts; Event schema no longer implicit. |
| No phase requires future work | ✅ Each phase uses only earlier outputs + fixtures; new event types render via existing config (no forward reference). |
| No deadlocks / mutual blocking | ✅ Parallel sets (P1/P2/P3 and P5/P6/P7/P8) have no inter-dependencies. |
| Every phase deployable/testable | ✅ Each has standalone acceptance criteria; P1 and P4 are demoable end-to-end; P2/P3 verified via golden files. |
| Cross-cutting decisions resolved early | ✅ All in P0. |
| Rework minimized | ✅ Self-host-first + frozen contracts + additive extensions. |
| Optimized for parallel AI agents | ✅ 3-way then 4-way fan-out with single-writer contract rule. |
| Critical path identified | ✅ P0→P2→P4→P5. |

**All checks pass.**

### Residual ambiguities to confirm during P0 (flagged, not blocking)
- Exact CV/VLM confidence thresholds and the labeled eval set composition (define alongside the P2/P5 acceptance harness).
- End-to-end p95 latency budget for P4 (set a target before integration).
- Concrete size/duration cap numbers and the friendly-rejection copy (P1).
- Default mapping profile sound choices (P3) — content, not architecture.

---

## Verification (how to validate the plan's execution)

This roadmap is verified per-phase by its **Acceptance Criteria**; the integrated checkpoints are:

1. **P0:** `docker-compose up` brings up Redis + MinIO + Bot API server; schema validators pass on fixtures and reject malformed events; CI green.
2. **P1:** Send a ≤2-min 1080p video → confirm validate→download→store→normalize(CFR)→stub-job-with-progress→placeholder-delivery; kill the worker mid-job and confirm retry/dead-letter.
3. **P2:** Run the detector over golden fixtures (CFR + VFR, cursor + cursor-free); assert transition recall ≥0.9, all `pts_ms` within ±1 frame, zero clicks on cursor-free input.
4. **P3:** Render the three output variants from a golden event list in one pass; measure SFX onset within ±1 frame; verify `-c:v copy` leaves video bit-identical; check license manifest present.
5. **P4 (MVP gate):** Send a real ≤2-min video through Telegram; verify all three export choices deliver correctly and failures recover cleanly.
6. **P5–P8:** Each validated by its own acceptance criteria (VLM call-count metric, generated-SFX placement, HITL approved-set fidelity, provider contract tests + license completeness).
