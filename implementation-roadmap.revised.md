# Revise `implementation-roadmap.md` for Diegetic / Foley Sound

## Context

**Why:** The updated Notion spec ([Auto-SFX Telegram Bot — Technical Spec & Architecture](https://app.notion.com/p/37bbe9e15dbc81c0ac4ac40b9096ce31)) adds **§15 — Diegetic / Foley Sound** and a new **§1 target-content profile**: the product is now primarily for **promo videos / ads** (mostly *diegetic Foley* — liquid pouring, taps, footsteps, impacts — plus cinematic transitions/whooshes), with cursor/click/typing demoted to a secondary "screen-recording" mode.

The current `implementation-roadmap.md` was written for the old framing (UI events first; Foley/VLM/generative SFX deferred to P5/P6). It is now mis-aligned in two structural ways:

1. **The frozen P0 Event schema can't represent Foley.** Verified in code: [src/autosfx/schemas/event.py](src/autosfx/schemas/event.py) defines a strictly **point-in-time** `Event` (`frame_idx`, `pts_ms`, no interval / no `intensity` / no symbolic-vs-diegetic family / no taxonomy). [interfaces/vision_provider.py](src/autosfx/interfaces/vision_provider.py) `classify()` is **single-frame** only — no temporal video-segment captioning. [schemas/mapping.py](src/autosfx/schemas/mapping.py) keys rules on `event_type`+`modifiers` with arbitrary string categories — no AudioSet taxonomy.
2. **Sequencing is wrong for the new value path.** Foley needs Gemini video-captioning + ElevenLabs Text-to-SFX, both buried in P5/P6. Per the spec these are the *primary* sound path for the bulk of inputs and must move into the MVP.

**Confirmed decisions (this session):** Foley is **in the MVP**; mix realism is **configurable as profiles** (default = subtle accents over original audio); Layer 3 end-to-end V2A (GPU) stays **optional/deferred**.

**Outcome:** A revised roadmap that (a) inserts an escalated **contract amendment** phase (the single-writer change P0 explicitly anticipated), (b) re-anchors detection on transitions/whooshes + diegetic Foley, (c) pulls the Foley/VLM/generative-SFX layer into the MVP-critical path, and (d) keeps Phases 0 and 1 marked complete and untouched.

**Note:** Phases 0 & 1 are **complete** — the revised roadmap documents them as done and does not re-open them. This task only edits `implementation-roadmap.md` (a planning doc); no source code changes are part of this task. The contract amendment is *described* in the roadmap as the next executable phase.

---

## The revised phase structure

```
P0 ✅  Foundations & Frozen Contracts            (DONE — unchanged)
P1 ✅  Transport & Media Backbone                (DONE — unchanged)

P0.1   Contract Amendment (Foley-ready)          ← NEW, escalated single-writer change; gates new work
          │
          ├──► P2  Deterministic Detection        (re-anchored: transitions/whooshes primary; UI conditional)
          ├──► P3  SFX Mapping & Render Engine     (expanded: interval/sustained cues, ducking, mix profiles)
          └──► PF  Diegetic Foley Layer            ← NEW MVP workstream (was P5/P6 material)
          │
          └──► P4  MVP Integration & Delivery      (wires P1+P2+P3+PF; Foley-capable; SHIPPABLE)
                    │
                    ├──► P5  Semantic UI Detection (selective VLM)   (secondary; smaller than before)
                    ├──► P6  Themes & Mastering polish
                    ├──► P7  HITL Preview/Edit       (now higher-value — Foley events benefit most)
                    ├──► P8  Scale & Partnerships    (Epidemic, Freesound, Qwen routing, tiers)
                    └──► P9  (optional) Ambient V2A — Layer 3, GPU, deferred
```

**New critical path:** `P0.1 → {PF | P2} → P4` (PF and P2 are the two longest/riskiest parallel workstreams; whichever is longer bounds MVP). Old path `P0→P2→P4→P5` is replaced.

---

## P0.1 — Contract Amendment (the linchpin section to add)

This is the escalation the old roadmap's single-writer rule reserved for. All additions are **additive / backward-compatible** (Phase 1 code does not read these fields; defaults preserve existing point-event behavior). JSON schemas must be regenerated via `python -m autosfx.schemas.export` and committed; contract tests updated.

**`Event` ([schemas/event.py](src/autosfx/schemas/event.py)) — add:**
- `event_family: EventFamily` enum `{SYMBOLIC, DIEGETIC}`, default `SYMBOLIC`.
- `EventType.FOLEY` — single generic diegetic type; the specific class lives in `taxonomy_tag` (avoids enum explosion, matches the taxonomy approach).
- `end_frame_idx: int | None`, `end_pts_ms: int | None` — interval support; `None` = point event (so `frame_idx`/`pts_ms` remain the onset).
- `intensity: float | None` ∈ [0,1] — motion/onset intensity for diegetic cues (from optical flow).
- `taxonomy_tag: str | None` — AudioSet-style class (e.g. `water_pour`, `footsteps`, `door_close`); drives Foley mapping.
- `description: str | None` — the caption text, used as the generation prompt by ElevenLabs.
- `DetectorSource` additions: `VLM_CAPTION` (Gemini temporal captioner), `OPTICAL_FLOW` (intensity/onset), `V2A` (Layer 3, reserved).
- Update `ALLOWED_MODIFIERS` to include `FOLEY` (no modifiers initially).

**`VisionProvider` ([interfaces/vision_provider.py](src/autosfx/interfaces/vision_provider.py)) — add a temporal method:**
- `async def caption_segment(segment: VideoSegmentRef, prompt: str) -> list[CaptionEvent]` returning timestamped `{taxonomy_tag, start_ms, end_ms, description, confidence}`.
- New models `VideoSegmentRef` (storage key + start/end ms) and `CaptionEvent`. Keep `classify()` for selective single-frame UI use. Update `StubVisionProvider` to implement the new method (adding an abstract method breaks stubs otherwise).

**`MappingProfile` / `MappingRule` ([schemas/mapping.py](src/autosfx/schemas/mapping.py)) — add:**
- Optional `taxonomy_tag: str | None` on `MappingRule`; resolution matches diegetic events by tag (most-specific-match, mirroring the existing modifier logic).
- A `resolution_mode` hint per rule (`LIBRARY` vs `GENERATE`) so a tag can route to a generated ElevenLabs cue vs a library/local sound.
- Per-profile **render/mix settings** (since realism = profiles): `mix_mode: accents | full` (default `accents`), ducking/sidechain params. Supports "decide later / both as profiles."

**`SfxResolution` ([schemas/event.py](src/autosfx/schemas/event.py)) / `AudioRef` ([interfaces/sfx_provider.py](src/autosfx/interfaces/sfx_provider.py)) — add sustained-cue fields:**
- `target_duration_ms: int | None`, `loop: bool = False`, `gain_db: float | None`, `fade_in_ms`/`fade_out_ms`, `duck: bool = False` — so the render engine can place/loop/pad/level/duck a sustained cue, not just drop a one-shot.

**Acceptance for P0.1:** schemas export & validators pass on both point and interval events; new diegetic fields round-trip; stubs implement the new vision method; CI green; JSON schema files regenerated and committed.

---

## Edits to the other phase definitions

- **P2 — Deterministic Detection:** Re-anchor narrative on **scene transitions / cuts → whoosh/impact** as the primary deterministic signal for promo/ads. PySceneDetect shot boundaries become a **shared artifact** consumed by PF (§15.7 step 1). Cursor/click + OCR/text become a **conditional UI mode** that self-activates only when a cursor is present (already the C4 framing — keep, but demote priority). Add optical-flow **intensity/onset curve** here as the shared "when" signal feeding both transition accents and Foley onset alignment (§15.4: align onsets to motion peaks).

- **P3 — SFX Mapping & Render Engine:** Expand scope beyond point one-shots: **interval-aware placement** (`adelay` onset + loop/pad to `target_duration_ms`), **per-cue gain/fade/ducking** (sidechain compression), **timeline merge** of UI + Foley events with overlap/conflict resolution (§15.7 step 3 — don't stack a generic whoosh over a specific pour), and **mix profiles** (`accents` default vs `full`). Still one filtergraph, three outputs (combined / full-mix / SFX-stem). `LocalProvider` covers UI/transition sounds.

- **PF — Diegetic Foley Layer (NEW):** Goal = produce timestamped diegetic `Event`s (family=DIEGETIC) with matched sounds for promo/ad content. Scope: reuse PySceneDetect shot boundaries → `GeminiProvider.caption_segment()` timestamped captions → parse into interval Events → **AudioSet taxonomy** normalization + precomputed `tag → candidate sounds` index → `ElevenLabsProvider` (Text-to-SFX, duration-matched, prompt-cached) implementing `SFXProvider.resolve` for `GENERATE` rules → optical-flow onset alignment sets `intensity` and snaps onset to motion peaks. Runs **parallel** to P2's classical CV pass; merges into one timeline in P3. Prereqs: P0.1, P1. New deps: `google-generativeai`, `elevenlabs` (keys already in [config.py](src/autosfx/config.py)).

- **P4 — MVP Integration & Delivery:** Now wires **P1 + P2 + P3 + PF**. MVP ships a promo/ad-capable product doing **both** Layer 1 (UI/transition SFX) **and** Layer 2 (diegetic Foley), export keyboard, mix-profile selection. Worker [pipeline.py](src/autosfx/worker/pipeline.py) DETECTING stub now runs classical CV **and** the Foley scene-understanding stage; RENDERING stub runs the expanded filtergraph.

- **P5 — Semantic UI Detection (selective VLM):** Kept but **reduced** — modal/notification/hover + typing-vs-paste refinement via single-frame `classify()`. Secondary mode now (screen-recording subset), no longer the post-MVP headline.

- **P6 — Themes & Mastering:** Sound themes/profiles beyond default; advanced ducking/sidechain/loudness; ElevenLabs prompt caching + cost caps. (ElevenLabs *core generation* moved into PF; P6 is polish.)

- **P7 — HITL Preview/Edit:** Re-justify as **higher-value** — the spec (§15.2) calls editability a key advantage of caption-then-generate; users review/adjust detected Foley events before render. Same mechanics as before.

- **P8 — Scale & Partnerships:** Unchanged in substance — Epidemic Partner API, Freesound + license tracking, self-hosted Qwen2.5-VL + smart routing, per-user tiers, >2 GB link delivery.

- **P9 — Ambient V2A (NEW, optional/deferred):** Layer 3 end-to-end Video-to-Audio (Kling-Foley / MMAudio / ElevenLabs OSS V2A) for continuous ambient beds, behind the same interfaces. **GPU workers; off the critical path; built only if ambient realism demands it** (per decision + spec §15.8).

## Edits to the framing sections

- **Decisions table:** add rows — *Target content = promo/ads (diegetic-primary)*; *Foley in MVP*; *Mix realism = profiles (default accents)*; *Layer 3 GPU deferred*.
- **Corrections:** add **C7** (Event schema must carry intervals/intensity/family/taxonomy — the P0.1 amendment) and **C8** (Foley/VLM/generative-SFX re-sequenced into the MVP, not P5/P6).
- **§1 Executive Summary / subsystems:** add a **Scene-Understanding (Foley)** sub-system under Detection; note SFX sourcing is now **generation-primary** (ElevenLabs) for the diegetic long tail, local pack for UI.
- **Dependency tree, Parallelization Matrix, Critical Path, Self-Review, Verification:** update to the new DAG (`P0.1 → {P2, P3, PF} → P4 → {P5..P9}`), new critical path, and add per-phase acceptance/verification for P0.1 and PF (e.g. Foley onset within caption granularity aligned to motion peaks; taxonomy mapping deterministic; generated-cue duration matches measured event length).

---

## Verification

This task's deliverable is the revised `implementation-roadmap.md`. Validate by review:
1. Phases 0 & 1 are present and marked ✅ complete, unchanged.
2. P0.1 lists every contract field addition above and is marked as the next executable phase, with the single-writer escalation rationale.
3. Foley (PF) appears as an MVP-critical workstream feeding P4; Gemini captioning + ElevenLabs are no longer P5/P6-only.
4. New DAG, critical path, parallelization matrix, and verification checklist are internally consistent (no back-edges; every phase uses only earlier outputs + the amended contracts).
5. Cross-check each claim against the spec: §1 target profile, §15.1–15.8 (two families, caption-then-generate, onset timing, AudioSet taxonomy, pipeline changes, GPU note) and confirmed decisions (Foley-in-MVP, profile-based mix, GPU deferred).
