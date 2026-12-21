import { useState } from "react";

import { useAssets } from "../api/hooks";
import {
  useAssetDownloadUrl,
  useMarkFinal,
  useRenderPlan,
  useRenders,
  useSaveRenderSettings,
  useStartRender,
} from "../api/renders";
import { useJobs } from "../api/studio";
import type { RenderPlan, RenderSettings, RenderVersion, Timeline, Transition } from "../api/types";

const TRANSITION_LABEL: Record<Transition, string> = {
  cut: "Hard cut",
  crossfade: "Crossfade",
  dip_black: "Dip to black",
  dip_white: "Dip to white",
  slide: "Slide",
  wipe: "Wipe",
  zoom: "Zoom",
  smooth: "Smooth slide",
};

const PHASE_LABEL: Record<string, string> = {
  voiceover: "Recording the voiceover",
  rendering: "Assembling the ad",
};

interface Props {
  projectId: number;
  onNeedStoryboard: () => void;
  onNeedScenes: () => void;
}

export function FinalAdPanel({ projectId, onNeedStoryboard, onNeedScenes }: Props) {
  const plan = useRenderPlan(projectId);

  if (plan.isPending) return <p className="muted">Loading…</p>;
  if (plan.error) return <p className="error">{plan.error.message}</p>;
  if (!plan.data) {
    return (
      <div className="card">
        <p>Approve a storyboard and its scenes first; the final ad is assembled from them.</p>
        <button className="btn primary" onClick={onNeedStoryboard}>
          Go to storyboard
        </button>
      </div>
    );
  }
  return <Editor projectId={projectId} plan={plan.data} onNeedScenes={onNeedScenes} />;
}

function Editor({ projectId, plan, onNeedScenes }: { projectId: number; plan: RenderPlan; onNeedScenes: () => void }) {
  const [draft, setDraft] = useState<RenderSettings | null>(null);
  const settings = draft ?? plan.settings;
  const save = useSaveRenderSettings(projectId);
  const start = useStartRender(projectId);
  const jobs = useJobs(projectId);
  const music = useAssets(projectId, "audio");
  const active = jobs.data?.find((j) => j.kind === "render" && (j.status === "queued" || j.status === "running"));
  const busy = save.isPending || start.isPending || Boolean(active);

  const update = (patch: Partial<RenderSettings>) => setDraft({ ...settings, ...patch });
  const setOverride = (sceneId: string, value: string) => {
    const overrides = { ...settings.transition_overrides };
    if (value) overrides[sceneId] = value as Transition;
    else delete overrides[sceneId];
    update({ transition_overrides: overrides });
  };
  const saveDraft = async () => {
    if (draft) {
      await save.mutateAsync(draft);
      setDraft(null);
    }
  };
  const render = async () => {
    await saveDraft();
    await start.mutateAsync();
  };
  const notReady = plan.scenes.filter((s) => !s.ready);
  const styles = plan.options.voices.find((v) => v.id === settings.voice)?.styles ?? [];
  const error = save.error ?? start.error;

  return (
    <div className="stack">
      <div className="page-head">
        <p className="muted small">From approved storyboard v{plan.storyboard_version}</p>
      </div>

      <section className="card stack" aria-label="Scenes">
        <h3>Scenes</h3>
        <ol className="readiness">
          {plan.scenes.map((s) => (
            <li key={s.scene_id} className={s.ready ? "ok" : "missing"}>
              {s.ready ? "✓" : "✗"} Scene {s.index + 1}
              {s.ready ? (
                <span className="muted small">
                  {" "}
                  · {s.cut}s{s.clip_version ? ` · clip v${s.clip_version}` : " · your footage"}
                </span>
              ) : (
                <span className="error small">: {s.problem}</span>
              )}
            </li>
          ))}
        </ol>
        {notReady.length > 0 && (
          <div className="actions">
            {notReady.map((s) => (
              <span key={s.scene_id} className="error small">
                Scene {s.index + 1}: {s.problem}
              </span>
            ))}
            <button className="btn" onClick={onNeedScenes}>
              Go to scenes
            </button>
          </div>
        )}
      </section>

      <section className="card stack" aria-label="Timeline">
        <h3>Timeline · {plan.timeline.total_seconds.toFixed(1)}s</h3>
        <TimelineStrip timeline={plan.timeline} scenes={plan.scenes.length} />
        {plan.timeline.warnings.map((w) => (
          <p key={w} className="warn small">
            {w}
          </p>
        ))}
        {draft && <p className="muted small">Unsaved changes — save to refresh the timeline.</p>}
      </section>

      <section className="card stack" aria-label="Voice">
        <h3>Voiceover</h3>
        <label>
          Voice
          <select
            value={settings.voice}
            onChange={(e) => {
              const next = plan.options.voices.find((v) => v.id === e.target.value);
              const keep = next?.styles.includes(settings.voice_style);
              update({ voice: e.target.value, voice_style: keep ? settings.voice_style : "" });
            }}
          >
            {plan.options.voices.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            ))}
          </select>
        </label>
        {styles.length > 0 && (
          <label>
            Style
            <select value={settings.voice_style} onChange={(e) => update({ voice_style: e.target.value })}>
              <option value="">Default</option>
              {styles.map((s) => (
                <option key={s} value={s}>
                  {s.replace(/_/g, " ")}
                </option>
              ))}
            </select>
          </label>
        )}
        {plan.options.tts_backend !== "speech" && (
          <label>
            Delivery style
            <textarea
              rows={2}
              maxLength={500}
              value={settings.voice_instructions}
              placeholder="e.g. Warm, upbeat, a little nostalgic"
              onChange={(e) => update({ voice_instructions: e.target.value })}
            />
          </label>
        )}
      </section>

      <section className="card stack" aria-label="Transitions">
        <h3>Transitions</h3>
        <div className="row-form">
          <label>
            Default
            <select
              value={settings.default_transition}
              onChange={(e) => update({ default_transition: e.target.value as Transition })}
            >
              {plan.options.transitions.map((t) => (
                <option key={t} value={t}>
                  {TRANSITION_LABEL[t]}
                </option>
              ))}
            </select>
          </label>
          <label>
            Length {settings.transition_seconds.toFixed(1)}s
            <input
              type="range"
              min={0.2}
              max={0.5}
              step={0.1}
              value={settings.transition_seconds}
              onChange={(e) => update({ transition_seconds: Number(e.target.value) })}
            />
          </label>
        </div>
        <ul className="boundaries">
          {plan.scenes.slice(0, -1).map((s) => (
            <li key={s.scene_id}>
              <label>
                Scene {s.index + 1} → {s.index + 2}
                <select
                  value={settings.transition_overrides[s.scene_id] ?? ""}
                  onChange={(e) => setOverride(s.scene_id, e.target.value)}
                >
                  <option value="">Default ({TRANSITION_LABEL[settings.default_transition]})</option>
                  {plan.options.transitions.map((t) => (
                    <option key={t} value={t}>
                      {TRANSITION_LABEL[t]}
                    </option>
                  ))}
                </select>
              </label>
            </li>
          ))}
        </ul>
      </section>

      <section className="card stack" aria-label="Post-production">
        <h3>Post-production</h3>
        <Check label="Captions (voiceover)" checked={settings.captions} onChange={(v) => update({ captions: v })} />
        <Check label="Titles (on-screen text)" checked={settings.titles} onChange={(v) => update({ titles: v })} />
        <Check label="End card" checked={settings.end_card} onChange={(v) => update({ end_card: v })} />
        {settings.end_card && (
          <label>
            End card call to action
            <input
              maxLength={200}
              value={settings.end_card_cta}
              onChange={(e) => update({ end_card_cta: e.target.value })}
            />
          </label>
        )}
        <Check
          label="Logo watermark (corner)"
          checked={settings.logo_watermark}
          onChange={(v) => update({ logo_watermark: v })}
        />
        <div className="row-form">
          <label>
            Music
            <select
              value={settings.music_asset_id ?? ""}
              onChange={(e) => update({ music_asset_id: e.target.value ? Number(e.target.value) : null })}
            >
              <option value="">None (voiceover only)</option>
              {music.data?.items
                .filter((a) => a.status === "ready")
                .map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.original_filename}
                  </option>
                ))}
            </select>
          </label>
          {settings.music_asset_id && (
            <label>
              Music level {settings.music_volume_db} dB
              <input
                type="range"
                min={-30}
                max={-6}
                step={1}
                value={settings.music_volume_db}
                onChange={(e) => update({ music_volume_db: Number(e.target.value) })}
              />
            </label>
          )}
        </div>
        {!music.data?.items.length && (
          <p className="muted small">Upload an audio file in the Assets tab to use it as music.</p>
        )}
      </section>

      {error && <p className="error">{error.message}</p>}
      {active && (
        <div className="banner info" role="status">
          <span className="spinner" aria-hidden /> {PHASE_LABEL[active.phase] ?? "Queued"}…
        </div>
      )}
      <div className="actions">
        <button className="btn" disabled={!draft || busy} onClick={() => void saveDraft()}>
          Save settings
        </button>
        <button className="btn primary" disabled={!plan.ready || busy} onClick={() => void render()}>
          Render final ad · voice ≈ ${plan.tts.estimate_usd.toFixed(2)}
        </button>
      </div>

      <RenderVersions projectId={projectId} />
    </div>
  );
}

function Check({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="check">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {label}
    </label>
  );
}

function TimelineStrip({ timeline, scenes }: { timeline: Timeline; scenes: number }) {
  const total = timeline.total_seconds || 1;
  const pct = (s: number) => `${(s / total) * 100}%`;
  const cuts = timeline.clips.length ? timeline.clips : [];
  return (
    <div className="timeline" aria-hidden>
      <div className="timeline-track">
        {cuts.map((c, i) => {
          const next = i + 1 < cuts.length ? cuts[i + 1].start : timeline.end_card?.start ?? total - timeline.hold_seconds;
          return (
            <div key={c.scene_id} className="tl-scene" style={{ left: pct(c.start), width: pct(next - c.start) }}>
              {i + 1}
            </div>
          );
        })}
        {timeline.end_card && (
          <div className="tl-scene tl-end" style={{ left: pct(timeline.end_card.start), width: pct(timeline.end_card.seconds) }}>
            End
          </div>
        )}
        {timeline.hold_seconds > 0 && (
          <div className="tl-scene tl-hold" style={{ left: pct(total - timeline.hold_seconds), width: pct(timeline.hold_seconds) }} />
        )}
      </div>
      <div className="timeline-track voice">
        {timeline.voice.map((v) => (
          <div key={`${v.scene_id}-${v.start}`} className="tl-voice" title={v.text} style={{ left: pct(v.start), width: pct(v.seconds) }}>
            {v.text}
          </div>
        ))}
      </div>
      {scenes === 0 && <p className="muted small">No scenes.</p>}
    </div>
  );
}

function RenderVersions({ projectId }: { projectId: number }) {
  const renders = useRenders(projectId);
  if (!renders.data?.length) return null;
  return (
    <section className="card stack" aria-label="Renders">
      <h3>Renders</h3>
      <ul className="renders">
        {renders.data.map((r) => (
          <RenderItem key={r.id} projectId={projectId} render={r} />
        ))}
      </ul>
    </section>
  );
}

function RenderItem({ projectId, render }: { projectId: number; render: RenderVersion }) {
  const url = useAssetDownloadUrl(projectId, render.asset_id);
  const final = useMarkFinal(projectId);
  return (
    <li className="render-item">
      {url.data ? <video className="preview" src={url.data} controls preload="metadata" /> : <div className="preview placeholder">…</div>}
      <div className="stack">
        <strong>
          v{render.version} · {render.duration_seconds.toFixed(1)}s
          {render.final && <span className="badge ok-badge"> Final ✓</span>}
        </strong>
        <span className="muted small">
          {render.storyboard_version ? `Storyboard v${render.storyboard_version} · ` : ""}
          {new Date(render.created_at).toLocaleString()}
        </span>
        {render.warnings.map((w) => (
          <span key={w} className="warn small">
            {w}
          </span>
        ))}
        <div className="actions">
          {url.data && (
            <a className="btn" href={url.data} download>
              Download
            </a>
          )}
          {!render.final && (
            <button className="btn" disabled={final.isPending} onClick={() => final.mutate(render.version)}>
              Mark v{render.version} final
            </button>
          )}
        </div>
      </div>
    </li>
  );
}
