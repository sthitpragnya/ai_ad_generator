# AI-Assisted Ad Generation Platform

## Problem
Experienced ad creators at a UGC/ad freelancing business spend too much to produce a single production-grade video ad. Traditional agency production runs about $2,000–$4,000 and ~4 weeks per video. Existing AI tools collapse the process into zero-shot prompt-to-video, which seasoned creators can't use for client work: there is no storyboarding, no keyframe sign-off, no iterative refinement, and no way to jump back to an earlier stage. Left unsolved, the business either keeps paying agency-level costs per ad or delivers AI output that doesn't meet client standards.

## Evidence
- **Customer request**: a specific customer (UGC/ad freelancing business) asked for this capability.
- **Industry trend**: agencies and brands are shifting creative volume to AI. In the Cloaked case study (https://getcrux.ai/case-studies/cloaked-ai-ad-campaigns-creative-pyramid):
  - Agency videos cost **$2,000–$4,000** and take **~4 weeks** to reach the ad account.
  - AI-generated layers account for **close to half of purchases**.
  - Creative output **more than tripled in 4–5 months**, to **600–800 creatives/month** (goal: 8,000–10,000).
  - Insight-to-live time dropped from **weeks or months to hours**.
- **Caveat**: Cloaked's AI layer is mostly static and low-fidelity video. Demand for *process-driven, multi-scene, production-grade* AI video is not shown by this source. **Assumption — needs validation via customer interview.**
- Customer's own baseline (current cost per ad, turnaround, monthly volume, prior tools tried and why they failed): **TBD — needs validation via customer interview.**

## Users
- **Primary**: Seasoned ad/UGC creators at a freelancing business who produce video ads for their own clients. The trigger is a new client brief that needs a finished video ad. The creator owns the whole process and approves every stage on the client's behalf.
- **Not for**:
  - The creator's end clients. There is no client-facing access or approval in this version.
  - Casual users who want one-click prompt-to-video.
  - The general public. Access is invite-only through a whitelist.

## Hypothesis
We believe **a staged, checkpointed ad-production pipeline (brief → concepts → storyboard → keyframes → per-scene video → audio → post-production), where each scene can be built and reworked on its own**, will **cut the cost and turnaround of a production-grade video ad** for **experienced UGC/ad creators at a freelancing business**.
We'll know we're right when **cost per finished ad is below $X (vs. the $2–4K agency baseline), brief-to-final takes under Y days, and Z% of delivered ads are accepted by the creator's clients**.

## Success Metrics
| Metric | Target | How measured |
|---|---|---|
| AI provider cost per finished ad | X — TBD | Sum of credits debited per project (1 credit = $1 of provider cost) |
| Brief-to-final turnaround | Y — TBD | Time from project creation to final render |
| Client acceptance of delivered ads | Z% — TBD | Creator-reported accept/reject per delivered ad |
| Whitelisted creators completing at least one ad end-to-end | TBD | Count of users with ≥1 final render |
| Refinement effort per ad | TBD — baseline to be observed | Count of storyboard/keyframe/scene iterations and checkpoint rollbacks per project |

## Scope
**MVP**: A whitelisted demo where multiple creators each log in and produce a finished multi-scene video ad in a **single aspect ratio**:
- **Multi-user**: invite-only login. Each creator has their own isolated projects, brand kits, assets and progress, not a single shared state.
- **Workspace and projects**: each creator has one workspace, which holds multiple projects (typically one per client ad). Each project has exactly one brand kit.
- **Bring your own assets**: creators supply each project's brand kit (logo, colours, claims) and can upload their own images and footage for use in scenes. Assets belong to a single project and are not shared across projects.
- **Staged agency-style process**, with the creator approving each stage:
  - brief → creative concepts → storyboard → keyframes → video → audio → post-production
  - refinement loops at the storyboard and keyframe stages, repeatable as often as needed
  - checkpoints the creator can jump back to, without losing later work by default
- **Independent per-scene builds**: an ad has multiple scenes. Each scene can be generated, quality-checked, refined and regenerated without affecting the other scenes. The ad reassembles from the approved version of each scene.
- **Finished output**: voiceover, music, and basic post-production (captions, logo overlay, end card) assembled into one downloadable ad.

**Immediate add-on once the core is built: credits**
- Each whitelisted account gets a fixed free allotment of credits (amount TBD), to allow demos while preventing abuse.
- Credits are debited at a 1:1 ratio with actual provider cost for every LLM call. See the open question on other generation calls.
- Generation is blocked when credits run out.

**Out of scope**
- Payments and paid top-ups: much later. Credits come first.
- Multiple aspect-ratio variants (9:16, 1:1, 16:9): deferred. MVP is a single aspect ratio.
- Extended brand assets such as font families and other style assets beyond the core brand kit: deferred to a later version.
- Collaboration (multi-user editing, client review and approval portals): the creator approves and manages the client for now.
- Publishing directly to ad platforms (Meta, TikTok, etc.): not requested.
- Ad performance analytics: not requested.
- Public signup: access stays whitelist-only.
- AI music generation: no OpenAI model on Foundry provides it. Music comes from tracks the creator uploads, or the ad uses voiceover only.
- AI providers other than Azure Foundry (all non-video calls) and OpenRouter (video only): excluded by the cost constraint below.

## Constraints
- **AI providers**: split across two providers.
  - **Azure AI Foundry (OpenAI models), paid from Azure credits**, for everything except video:
    - LLM and vision QC: an OpenAI chat model
    - keyframes: gpt-image
    - voiceover: gpt-4o-mini-tts
    - caption timing: gpt-4o-transcribe
  - **OpenRouter, for video generation only.** This is the one AI cost outside the Azure credits. The model is **`minimax/hailuo-3-max`**. The Sora 2 deployment on Azure failed.
- **Video format follows the chosen video model's limits** (resolution, aspect ratios, clip length, image-to-video support). The single MVP aspect ratio must be one the model supports.
- **Spend ceilings**: Azure credits and the OpenRouter balance are tracked separately. Each provider has its own global cap, alongside the per-user credits, and generation on that provider stops when its cap is reached.

## Delivery Milestones
<!-- Business outcomes, not engineering tasks. /plan turns each into a plan. -->
<!-- Status: pending | in-progress | complete -->

| # | Milestone | Outcome | Status | Plan |
|---|---|---|---|---|
| 1 | Whitelisted multi-user workspace | Invited creators can log in to their own workspace (one per user), create multiple projects with one brand kit each, and upload their own assets and footage, isolated per user | complete | `~/.claude/plans/staged-marinating-bachman.md` |
| 2 | Concept & storyboard studio | A creator turns a brief into concepts and a storyboard, refines it in loops, and can jump back to earlier checkpoints | complete | `~/.claude/plans/staged-marinating-bachman.md` (M2 section) |
| 3 | Per-scene keyframes & video | Each scene gets keyframes and video, with QC, that the creator can refine and regenerate scene-by-scene without touching other scenes | in-progress | `~/.claude/plans/staged-marinating-bachman.md` (M3 section) |
| 4 | Finished ad | Approved scenes plus voiceover, creator-uploaded music (optional) and post-production assemble into one downloadable single-ratio ad | pending | — |
| 5 | Credits | Each account has a fixed free credit allotment. Every Azure OpenAI call's cost is debited 1:1, and generation stops at zero or when the global spend ceiling is hit | pending | — |

## Open Questions
- [x] ~~Does the 1:1 credit debit apply only to LLM calls?~~ Resolved: every AI call is debited at actual cost, both Azure calls (LLM, image, TTS, transcription) and OpenRouter video calls.
- [x] ~~Is Sora 2 usable on Azure?~~ Resolved: the deployment failed, so video moves to OpenRouter.
- [x] ~~Which video model on OpenRouter? Does it support image-to-video?~~ Resolved: `minimax/hailuo-3-max`. It supports image-to-video through `frame_images` (first_frame and last_frame) and also takes `input_references`.
- [x] ~~Resolutions, aspect ratios, clip lengths, price, sync or job-based?~~ Resolved: 768p or 480p; 21:9, 16:9, 4:3, 1:1, 3:4 or 9:16; **whole-second clips of 5–15s only**; from $0.05/s. Job-based: submit (202), poll `GET /videos/{id}`, download from `/content`; an optional webhook is available.
- [x] ~~Does OpenRouter report actual cost per video call?~~ Resolved: yes, `usage.cost` (USD) on the finished job. Failed generations (502) are not billed.
- [ ] Does Hailuo 3 Max reject reference images containing people? This is not documented. To be checked with a live 5s/480p test (about $0.25) once `OPENROUTER_API_KEY` is set.
- [ ] Does "no cost beyond Azure credits" also mean hosting the whole stack on Azure (Blob Storage, Postgres, Redis, self-hosted Temporal)?
- [ ] Which type of Azure credits are these (sponsorship, startup program, or an EA commitment)? Can they pay for Marketplace items?
- [ ] What is the global spend ceiling amount?
- [ ] Is the free credit allotment per account, granted once, or refreshed periodically? What is the amount?
- [ ] Checkpoint semantics: when a creator jumps back to an earlier stage, are later-stage outputs kept as alternate branches or discarded?
- [ ] Should QC auto-retries be capped per scene, and should creators see the remaining attempts and credit cost before triggering them?
- [ ] Does the creator need to see an estimated credit cost before each expensive generation step?
- [ ] Which minimum brand-kit fields are required to start a project (logo, colours, claims, product URL)?
- [ ] Is a product URL scrape (auto-extracted brand kit) needed in the MVP, or are manually provided assets enough?
- [ ] What are the customer's baseline cost per ad, turnaround and monthly volume? These are needed to set X, Y and Z.
- [ ] Which single aspect ratio is the MVP default?

## Risks
| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Video-model quality, especially consistency across scenes, falls short of what seasoned creators accept for client work | Medium | High | Keyframe-first refinement and per-scene QC/regenerate. Validate output with the customer early (milestone 3) |
| Refinement loops and QC retries burn provider cost faster than expected, eroding the cost advantage | High | High | Credits with 1:1 cost debit, capped retries, visible cost per step |
| Demo abuse or runaway spend before credits ship | Medium | Medium | Whitelist-only access from milestone 1. Credits are the immediate next add-on |
| The reference architecture's flow (concept and storyboard approval gates, then per-scene regenerate) doesn't yet cover keyframe refinement loops or jumping back to checkpoints | Medium | Medium | Address explicitly in `/plan` for milestones 2–3 |
| Demand for process-driven production-grade AI video is unproven beyond one customer | Medium | High | Treat the customer as the design partner. Validate with interviews and demo usage metrics |
| Provider pricing changes alter the 1:1 credit economics | Medium | Low | Debit actual per-call cost rather than fixed prices |
| No suitable video model is available on OpenRouter (missing image-to-video support, quality, or price), or the chosen model is removed later | Medium | High | Keep the video step behind a provider interface, so swapping models is a config change. Fallback scene sources are animated gpt-image keyframes or creator-uploaded footage, so ads can still be finished without generated video |
| OpenRouter video spend is outside the Azure credits and could grow fast | Medium | High | A separate OpenRouter spend cap and kill switch. Debit per-user credits at actual cost |
| The video model's content policy rejects people or faces in reference images, or real logos, which blocks UGC-style scenes | Medium | High | Overlay logos in post-production rather than generating them. Use uploaded footage for scenes with talent. Validate early with a spike |
| Azure content filters reject prompts or images mid-pipeline | Medium | Medium | Treat as non-retryable. Route to a prompt rewrite or flag the scene to the creator |
| Azure credits run out mid-demo | Medium | High | Global spend ceiling with a kill switch, plus Azure budget alerts |

---
*Status: DRAFT — requirements only. Implementation planning pending via /plan. Reference architecture: `ai-ad-agent-core-architecture.md`.*
