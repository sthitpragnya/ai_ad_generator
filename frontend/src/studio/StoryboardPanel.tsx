import { useEffect, useState } from "react";

import { useAssets } from "../api/hooks";
import {
  activeJob,
  useApproveStoryboard,
  useBrief,
  useJobs,
  useRefineStoryboard,
  useRestoreStoryboard,
  useSaveStoryboard,
  useStoryboard,
  useStoryboards,
} from "../api/studio";
import type { GenerationMode, Scene, StoryboardContent, StoryboardMeta } from "../api/types";

const MODES: { value: GenerationMode; label: string }[] = [
  { value: "image_to_video", label: "Keyframe → video" },
  { value: "text_to_video", label: "Text → video" },
  { value: "still", label: "Still + camera move" },
  { value: "uploaded_footage", label: "Uploaded footage" },
];

const SOURCE_LABEL: Record<StoryboardMeta["source"], string> = {
  generated: "Generated",
  edited: "Edited",
  refined: "Refined",
  restored: "Restored",
};

function newSceneId(): string {
  return globalThis.crypto?.randomUUID?.() ??
    "10000000-1000-4000-8000-100000000000".replace(/[018]/g, (c) =>
      (Number(c) ^ (Math.random() * 16) >> (Number(c) / 4)).toString(16),
    );
}

function blankScene(): Scene {
  return {
    scene_id: newSceneId(),
    duration_seconds: 5,
    shot_prompt: "",
    camera: "",
    vo_line: "",
    on_screen_text: "",
    generation_mode: "image_to_video",
    asset_id: null,
  };
}

function move<T>(items: T[], from: number, to: number): T[] {
  const next = [...items];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}

export function StoryboardPanel({
  projectId,
  onNeedConcept,
}: {
  projectId: number;
  onNeedConcept: () => void;
}) {
  const versions = useStoryboards(projectId);
  const latest = versions.data?.[0]?.version ?? null;
  const [pinned, setPinned] = useState<number | null>(null); // null = follow the latest version
  const selected = pinned ?? latest;

  if (versions.isPending) return <p className="muted">Loading storyboards…</p>;
  if (versions.error) return <p className="error">{versions.error.message}</p>;
  if (!versions.data.length || selected === null) {
    return (
      <div className="card">
        <p>No storyboard yet. Build one from a concept.</p>
        <button className="btn primary" onClick={onNeedConcept}>
          Go to concepts
        </button>
      </div>
    );
  }

  return (
    <div className="storyboard-layout">
      <VersionRail
        versions={versions.data}
        selected={selected}
        onSelect={(v) => setPinned(v === latest ? null : v)}
      />
      <StoryboardEditor
        key={selected}
        projectId={projectId}
        version={selected}
        isLatest={selected === latest}
        approved={versions.data.some((v) => v.version === selected && v.approved)}
        onNewVersion={() => setPinned(null)}
      />
    </div>
  );
}

function VersionRail({
  versions,
  selected,
  onSelect,
}: {
  versions: StoryboardMeta[];
  selected: number;
  onSelect: (version: number) => void;
}) {
  return (
    <nav className="version-rail" aria-label="Storyboard versions">
      <h3 className="small muted">Versions</h3>
      <ol>
        {versions.map((v) => (
          <li key={v.version}>
            <button
              className={`version ${v.version === selected ? "current" : ""}`}
              aria-current={v.version === selected}
              onClick={() => onSelect(v.version)}
            >
              <span className="version-head">
                <strong>v{v.version}</strong>
                {v.approved && <span className="badge ok-badge">Approved</span>}
              </span>
              <span className="small muted">
                {SOURCE_LABEL[v.source]}
                {v.parent_version !== null && ` from v${v.parent_version}`} · {v.scene_count} scenes ·{" "}
                {v.total_seconds}s
              </span>
              {v.note && <span className="small muted note">“{v.note}”</span>}
              <span className="small muted">{new Date(v.created_at).toLocaleString()}</span>
            </button>
          </li>
        ))}
      </ol>
    </nav>
  );
}

function StoryboardEditor({
  projectId,
  version,
  isLatest,
  approved,
  onNewVersion,
}: {
  projectId: number;
  version: number;
  isLatest: boolean;
  /** From the versions list: approval moves between versions; cached version content does not. */
  approved: boolean;
  onNewVersion: () => void;
}) {
  const board = useStoryboard(projectId, version);
  const brief = useBrief(projectId);
  const jobs = useJobs(projectId);
  const videos = useAssets(projectId, "video");
  const save = useSaveStoryboard(projectId);
  const restore = useRestoreStoryboard(projectId);
  const approve = useApproveStoryboard(projectId);
  const refine = useRefineStoryboard(projectId);

  const [draft, setDraft] = useState<StoryboardContent | null>(null);
  const [dirty, setDirty] = useState(false);
  const [note, setNote] = useState("");
  const [instructions, setInstructions] = useState("");
  const [scope, setScope] = useState<string[]>([]);

  useEffect(() => {
    if (board.data) {
      setDraft(structuredClone(board.data.content));
      setDirty(false);
    }
  }, [board.data]);

  if (board.isPending || !draft) return <p className="muted">Loading v{version}…</p>;
  if (board.error) return <p className="error">{board.error.message}</p>;

  const meta = board.data;
  const readOnly = !isLatest;
  const busy = Boolean(activeJob(jobs.data)) || refine.isPending;
  const total = draft.scenes.reduce((sum, s) => sum + (Number(s.duration_seconds) || 0), 0);
  const target = brief.data?.duration_seconds;
  const readyVideos = (videos.data?.items ?? []).filter((a) => a.status === "ready");

  const update = (content: StoryboardContent) => {
    setDraft(content);
    setDirty(true);
  };
  const setScene = (i: number, change: Partial<Scene>) =>
    update({ ...draft, scenes: draft.scenes.map((s, j) => (j === i ? { ...s, ...change } : s)) });
  const mutationError = save.error ?? restore.error ?? approve.error ?? refine.error;

  return (
    <div className="stack storyboard-editor">
      <div className="page-head">
        {readOnly ? (
          <h2>{draft.title}</h2>
        ) : (
          <label className="grow">
            Title
            <input
              value={draft.title}
              maxLength={200}
              onChange={(e) => update({ ...draft, title: e.target.value })}
            />
          </label>
        )}
        <div className="actions">
          {approved ? (
            <span className="badge ok-badge">Approved checkpoint</span>
          ) : (
            <button
              className="btn"
              disabled={dirty || approve.isPending}
              title={dirty ? "Save your changes first" : undefined}
              onClick={() => approve.mutate(version)}
            >
              Approve v{version}
            </button>
          )}
          {readOnly && (
            <button
              className="btn primary"
              disabled={restore.isPending}
              onClick={() => restore.mutate(version, { onSuccess: onNewVersion })}
            >
              Restore this version
            </button>
          )}
        </div>
      </div>

      {readOnly && (
        <p className="banner info small">
          Viewing v{version} (read-only). Restoring copies it forward as a new version; nothing is
          lost.
        </p>
      )}
      <p className={`small ${target && Math.abs(total - target) > target * 0.2 ? "error" : "muted"}`}>
        {draft.scenes.length} scenes · {total}s{target ? ` of ${target}s in the brief` : ""}
        {meta.concept_title && ` · Concept: ${meta.concept_title}`}
      </p>

      <ol className="scenes">
        {draft.scenes.map((s, i) => (
          <li key={s.scene_id} className="card scene-card" aria-label={`Scene ${i + 1}`}>
            <div className="scene-head">
              <strong>Scene {i + 1}</strong>
              {!readOnly && (
                <div className="actions">
                  <label className="inline small">
                    <input
                      type="checkbox"
                      checked={scope.includes(s.scene_id)}
                      onChange={(e) =>
                        setScope((cur) =>
                          e.target.checked ? [...cur, s.scene_id] : cur.filter((x) => x !== s.scene_id),
                        )
                      }
                    />
                    Refine target
                  </label>
                  <button
                    className="btn ghost small"
                    aria-label={`Move scene ${i + 1} up`}
                    disabled={i === 0}
                    onClick={() => update({ ...draft, scenes: move(draft.scenes, i, i - 1) })}
                  >
                    ↑
                  </button>
                  <button
                    className="btn ghost small"
                    aria-label={`Move scene ${i + 1} down`}
                    disabled={i === draft.scenes.length - 1}
                    onClick={() => update({ ...draft, scenes: move(draft.scenes, i, i + 1) })}
                  >
                    ↓
                  </button>
                  <button
                    className="btn ghost small danger"
                    aria-label={`Remove scene ${i + 1}`}
                    disabled={draft.scenes.length === 1}
                    onClick={() =>
                      update({ ...draft, scenes: draft.scenes.filter((_, j) => j !== i) })
                    }
                  >
                    ×
                  </button>
                </div>
              )}
            </div>
            <fieldset disabled={readOnly} className="scene-fields">
              <label>
                Shot
                <textarea
                  rows={2}
                  maxLength={2000}
                  value={s.shot_prompt}
                  onChange={(e) => setScene(i, { shot_prompt: e.target.value })}
                />
              </label>
              <div className="three-col">
                <label>
                  Seconds
                  <input
                    type="number"
                    min={1}
                    max={s.generation_mode === "uploaded_footage" ? 30 : 15}
                    step={0.5}
                    value={s.duration_seconds}
                    onChange={(e) => setScene(i, { duration_seconds: Number(e.target.value) })}
                  />
                </label>
                <label>
                  Camera
                  <input
                    maxLength={300}
                    value={s.camera}
                    onChange={(e) => setScene(i, { camera: e.target.value })}
                  />
                </label>
                <label>
                  Source
                  <select
                    value={s.generation_mode}
                    onChange={(e) =>
                      setScene(i, {
                        generation_mode: e.target.value as GenerationMode,
                        asset_id: e.target.value === "uploaded_footage" ? s.asset_id : null,
                      })
                    }
                  >
                    {MODES.map((m) => (
                      <option key={m.value} value={m.value}>
                        {m.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              {s.generation_mode === "uploaded_footage" && (
                <label>
                  Footage
                  <select
                    value={s.asset_id ?? ""}
                    onChange={(e) =>
                      setScene(i, { asset_id: e.target.value ? Number(e.target.value) : null })
                    }
                  >
                    <option value="">Choose a video…</option>
                    {readyVideos.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.original_filename}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <div className="two-col">
                <label>
                  Voiceover
                  <input
                    maxLength={500}
                    value={s.vo_line}
                    onChange={(e) => setScene(i, { vo_line: e.target.value })}
                  />
                </label>
                <label>
                  On-screen text
                  <input
                    maxLength={200}
                    value={s.on_screen_text}
                    onChange={(e) => setScene(i, { on_screen_text: e.target.value })}
                  />
                </label>
              </div>
            </fieldset>
          </li>
        ))}
      </ol>

      {!readOnly && (
        <>
          <button
            className="btn ghost"
            disabled={draft.scenes.length >= 12}
            onClick={() => update({ ...draft, scenes: [...draft.scenes, blankScene()] })}
          >
            + Add scene
          </button>

          <div className="card stack">
            <div className="row-form">
              <input
                placeholder="What changed? (optional note)"
                maxLength={500}
                value={note}
                onChange={(e) => setNote(e.target.value)}
              />
              <button
                className="btn primary"
                disabled={!dirty || save.isPending}
                onClick={() =>
                  save.mutate(
                    { base_version: version, content: draft, note },
                    {
                      onSuccess: () => {
                        setNote("");
                        onNewVersion();
                      },
                    },
                  )
                }
              >
                Save as v{version + 1}
              </button>
              {dirty && (
                <button
                  className="btn ghost"
                  onClick={() => {
                    setDraft(structuredClone(meta.content));
                    setDirty(false);
                  }}
                >
                  Discard changes
                </button>
              )}
            </div>
          </div>

          <div className="card stack">
            <label>
              Refine with AI
              <textarea
                rows={2}
                maxLength={2000}
                placeholder="e.g. Make the hook punchier and end on the product close-up"
                value={instructions}
                onChange={(e) => setInstructions(e.target.value)}
              />
            </label>
            <div className="actions">
              <button
                className="btn"
                disabled={busy || dirty || !instructions.trim()}
                title={dirty ? "Save or discard your changes first" : undefined}
                onClick={() =>
                  refine.mutate(
                    { version, instructions: instructions.trim(), scene_ids: scope },
                    {
                      onSuccess: () => {
                        setInstructions("");
                        setScope([]);
                      },
                    },
                  )
                }
              >
                Refine {scope.length ? `${scope.length} selected scene${scope.length > 1 ? "s" : ""}` : "whole storyboard"}
              </button>
              <span className="muted small">Creates a new version; this one stays as a checkpoint.</span>
            </div>
          </div>
        </>
      )}
      {mutationError && <p className="error">{mutationError.message}</p>}
    </div>
  );
}
