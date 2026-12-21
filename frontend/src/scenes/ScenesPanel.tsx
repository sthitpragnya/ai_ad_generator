import { useState } from "react";

import { useAssets } from "../api/hooks";
import { formatUsd, useClips, useKeyframes, useSceneActions, useSceneBoard } from "../api/scenes";
import type {
  Asset,
  AssetKind,
  Clip,
  Keyframe,
  QCReport,
  Resolution,
  SceneBoard,
  SceneRow,
  StillMotion,
} from "../api/types";
import { AssetPreview } from "../components/AssetPreview";

const MODE_LABEL = {
  image_to_video: "Keyframe → video",
  text_to_video: "Text → video",
  still: "Still + camera move",
  uploaded_footage: "Uploaded footage",
} as const;

const MOTIONS: { value: StillMotion; label: string }[] = [
  { value: "push_in", label: "Slow push in" },
  { value: "pull_out", label: "Slow pull out" },
  { value: "pan_left", label: "Pan left" },
  { value: "pan_right", label: "Pan right" },
];

const PHASE_LABEL: Record<string, string> = {
  generating: "Generating…",
  checking: "Checking quality…",
  submitting: "Sending to the video model…",
  downloading: "Saving the clip…",
  rendering: "Rendering…",
};

/** Minimal Asset for previewing a generated keyframe/clip by id. */
function generated(id: number, kind: AssetKind): Asset {
  return {
    id,
    kind,
    origin: "generated",
    original_filename: kind === "video" ? "clip.mp4" : "keyframe.png",
    content_type: kind === "video" ? "video/mp4" : "image/png",
    size_bytes: 0,
    status: "ready",
    version: 1,
    created_at: "",
  };
}

export function ScenesPanel({ projectId, onNeedStoryboard }: { projectId: number; onNeedStoryboard: () => void }) {
  const board = useSceneBoard(projectId);
  const [resolution, setResolution] = useState<Resolution>("480p");

  if (board.isPending) return <p className="muted">Loading scenes…</p>;
  if (board.error) return <p className="error">{board.error.message}</p>;
  if (!board.data) {
    return (
      <div className="card">
        <p>Scenes come from the approved storyboard. Approve a storyboard version first.</p>
        <button className="btn primary" onClick={onNeedStoryboard}>
          Go to storyboard
        </button>
      </div>
    );
  }

  const data = board.data;
  const { budget, scenes } = data;
  const approvedKeyframes = scenes.filter((s) => s.keyframe?.approved).length;
  const approvedClips = scenes.filter((s) => s.clip?.approved).length;
  return (
    <div className="stack">
      <div className="page-head">
        <p className="muted small">
          From storyboard v{data.storyboard_version} · keyframes approved{" "}
          {approvedKeyframes}/{scenes.filter((s) => s.needs_keyframe).length} · clips approved {approvedClips}/
          {scenes.filter((s) => s.scene.generation_mode !== "uploaded_footage").length}
        </p>
        <div className="actions">
          <span className="small muted" aria-label="Video budget today">
            Video today: {budget.used_today}/{budget.video_seconds_cap}s
          </span>
          <div className="segmented" role="radiogroup" aria-label="Video quality">
            {(["480p", "768p"] as const).map((r) => (
              <button
                key={r}
                role="radio"
                aria-checked={resolution === r}
                className={resolution === r ? "active" : ""}
                onClick={() => setResolution(r)}
              >
                {r === "480p" ? "Draft 480p" : "Final 768p"}
              </button>
            ))}
          </div>
        </div>
      </div>
      <ol className="scenes">
        {scenes.map((row) => (
          <SceneCard key={row.scene.scene_id} projectId={projectId} row={row} board={data} resolution={resolution} />
        ))}
      </ol>
    </div>
  );
}

function QCBadge({ qc }: { qc: QCReport }) {
  if (!qc.checked) return null;
  if (qc.passes === true) return <span className="badge ok-badge">QC ✓ {qc.score}/10</span>;
  if (qc.passes == null) return <span className="badge" title={qc.summary}>QC unavailable</span>;
  return (
    <details className="qc">
      <summary className="badge warn-badge">
        {qc.flagged ? "Flagged by QC" : "QC issues"} · {qc.score}/10
      </summary>
      <p className="small">{qc.summary}</p>
      <ul className="small">
        {qc.issues?.map((i, n) => (
          <li key={n}>
            <strong>{i.type.replace(/_/g, " ")}:</strong> {i.detail}
          </li>
        ))}
      </ul>
    </details>
  );
}

function SceneCard({
  projectId,
  row,
  board,
  resolution,
}: {
  projectId: number;
  row: SceneRow;
  board: SceneBoard;
  resolution: Resolution;
}) {
  const { scene } = row;
  const actions = useSceneActions(projectId, scene.scene_id);
  const busy = Boolean(row.active_job);
  const error = Object.values(actions).find((a) => a.error)?.error;

  return (
    <li className="card scene-card" aria-label={`Scene ${row.index + 1}`}>
      <div className="scene-head">
        <strong>
          Scene {row.index + 1} · {scene.duration_seconds}s · {MODE_LABEL[scene.generation_mode]}
        </strong>
        {row.active_job && (
          <span className="badge" role="status">
            <span className="spinner" aria-hidden /> {PHASE_LABEL[row.active_job.phase] ?? row.active_job.phase ?? "Queued"}
            {row.active_job.status === "queued" && " (queued)"}
          </span>
        )}
      </div>
      <p className="small">{scene.shot_prompt}</p>
      {row.video_problem && <p className="error small">{row.video_problem} Fix it in the Storyboard tab.</p>}
      {row.keyframe?.outdated && (
        <p className="warn small">The scene text changed since this keyframe was made; consider regenerating.</p>
      )}
      <div className="scene-columns">
        {row.needs_keyframe ? (
          <KeyframeColumn projectId={projectId} row={row} price={board.prices.image_usd} busy={busy} actions={actions} />
        ) : (
          <div className="muted small">
            {scene.generation_mode === "text_to_video"
              ? "No keyframe: the video is generated from the shot text."
              : "Uses your uploaded footage; nothing to generate."}
          </div>
        )}
        {scene.generation_mode === "still" && (
          <StillColumn projectId={projectId} row={row} busy={busy} actions={actions} />
        )}
        {(scene.generation_mode === "image_to_video" || scene.generation_mode === "text_to_video") && (
          <VideoColumn projectId={projectId} row={row} board={board} resolution={resolution} busy={busy} actions={actions} />
        )}
      </div>
      {error && <p className="error small">{error.message}</p>}
    </li>
  );
}

type Actions = ReturnType<typeof useSceneActions>;

function KeyframeColumn({
  projectId,
  row,
  price,
  busy,
  actions,
}: {
  projectId: number;
  row: SceneRow;
  price: number;
  busy: boolean;
  actions: Actions;
}) {
  const [showVersions, setShowVersions] = useState(false);
  const [instructions, setInstructions] = useState("");
  const [uploadId, setUploadId] = useState("");
  const versions = useKeyframes(projectId, row.scene.scene_id, showVersions);
  const images = useAssets(projectId, "image");
  const kf = row.keyframe;
  const uploads = (images.data?.items ?? []).filter((a) => a.status === "ready");

  return (
    <section className="stack scene-col" aria-label="Keyframe">
      <h4 className="small muted">Keyframe</h4>
      {kf ? (
        <>
          <AssetPreview projectId={projectId} asset={generated(kf.asset_id, "image")} />
          <div className="actions small">
            <span>
              v{kf.version} · {kf.source}
            </span>
            {kf.approved ? <span className="badge ok-badge">Approved</span> : null}
            <QCBadge qc={kf.qc} />
          </div>
        </>
      ) : (
        <div className="preview placeholder">No keyframe yet</div>
      )}
      <div className="actions">
        <button className="btn" disabled={busy || actions.generateKeyframe.isPending} onClick={() => actions.generateKeyframe.mutate()}>
          {kf ? "Regenerate" : "Generate"} · ~{formatUsd(price)}
        </button>
        {kf && !kf.approved && (
          <button className="btn primary" disabled={actions.approveKeyframe.isPending} onClick={() => actions.approveKeyframe.mutate(kf.version)}>
            Approve v{kf.version}
          </button>
        )}
      </div>
      {kf && (
        <div className="row-form">
          <input
            aria-label="Keyframe refine instructions"
            placeholder="Refine: e.g. warmer light, closer on the bottle"
            maxLength={2000}
            value={instructions}
            onChange={(e) => setInstructions(e.target.value)}
          />
          <button
            className="btn"
            disabled={busy || !instructions.trim()}
            onClick={() =>
              actions.refineKeyframe.mutate(
                { version: kf.version, instructions: instructions.trim() },
                { onSuccess: () => setInstructions("") },
              )
            }
          >
            Refine · ~{formatUsd(price)}
          </button>
        </div>
      )}
      {uploads.length > 0 && (
        <div className="row-form">
          <select aria-label="Use my own image" value={uploadId} onChange={(e) => setUploadId(e.target.value)}>
            <option value="">Use my own image…</option>
            {uploads.map((a) => (
              <option key={a.id} value={a.id}>
                {a.original_filename}
              </option>
            ))}
          </select>
          <button
            className="btn ghost"
            disabled={!uploadId}
            onClick={() => actions.uploadKeyframe.mutate(Number(uploadId), { onSuccess: () => setUploadId("") })}
          >
            Use as keyframe
          </button>
        </div>
      )}
      {row.keyframe_count > 1 && (
        <button className="btn ghost small" onClick={() => setShowVersions((v) => !v)}>
          {showVersions ? "Hide" : "Show"} {row.keyframe_count} versions
        </button>
      )}
      {showVersions && versions.data && (
        <ul className="version-strip">
          {versions.data.map((v: Keyframe) => (
            <li key={v.version} className={v.approved ? "approved" : ""}>
              <AssetPreview projectId={projectId} asset={generated(v.asset_id, "image")} />
              <span className="small">
                v{v.version} {v.parent_version ? `← v${v.parent_version}` : ""} · {v.source}
              </span>
              <QCBadge qc={v.qc} />
              {!v.approved && (
                <span className="actions">
                  <button className="btn ghost small" onClick={() => actions.approveKeyframe.mutate(v.version)}>
                    Approve
                  </button>
                  <button className="btn ghost small" onClick={() => actions.restoreKeyframe.mutate(v.version)}>
                    Restore
                  </button>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function videoBlocker(row: SceneRow, board: SceneBoard): string | null {
  if (row.video_problem) return "Fix the scene length first.";
  if (row.needs_keyframe && !row.keyframe?.approved) return "Approve a keyframe first.";
  if ((row.generate_seconds ?? 0) > board.budget.remaining) {
    return `Daily video limit: ${board.budget.remaining}s left today.`;
  }
  return null;
}

/** "Generates 5s, uses 2s": models render ≥5s whole seconds; the cut is trimmed in the edit. */
function lengthNote(row: SceneRow): string {
  const cut = row.scene.duration_seconds;
  const generated = row.generate_seconds ?? cut;
  return generated === cut ? `${cut}s` : `${generated}s (uses ${cut}s)`;
}

function ClipVersions({ projectId, row, actions }: { projectId: number; row: SceneRow; actions: Actions }) {
  const [show, setShow] = useState(false);
  const versions = useClips(projectId, row.scene.scene_id, show);
  if (row.clip_count < 2) return null;
  return (
    <>
      <button className="btn ghost small" onClick={() => setShow((v) => !v)}>
        {show ? "Hide" : "Show"} {row.clip_count} versions
      </button>
      {show && versions.data && (
        <ul className="version-strip">
          {versions.data.map((c: Clip) => (
            <li key={c.version} className={c.approved ? "approved" : ""}>
              <AssetPreview projectId={projectId} asset={generated(c.asset_id, "video")} />
              <span className="small">
                v{c.version} · {c.resolution}
                {c.keyframe_version ? ` · from keyframe v${c.keyframe_version}` : ""}
              </span>
              <QCBadge qc={c.qc} />
              {!c.approved && (
                <button className="btn ghost small" onClick={() => actions.approveClip.mutate(c.version)}>
                  Approve
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function ClipPreview({ projectId, clip }: { projectId: number; clip: Clip | null }) {
  if (!clip) return <div className="preview placeholder">No clip yet</div>;
  return (
    <>
      <AssetPreview projectId={projectId} asset={generated(clip.asset_id, "video")} />
      <div className="actions small">
        <span>
          v{clip.version} · {clip.resolution === "still" ? "still" : clip.resolution}
          {clip.cut_seconds != null && clip.cut_seconds !== clip.duration_seconds
            ? ` · ${clip.duration_seconds}s, uses ${clip.cut_seconds}s`
            : ""}
          {clip.cost_usd ? ` · ${formatUsd(clip.cost_usd)}` : ""}
        </span>
        {clip.approved && <span className="badge ok-badge">Approved</span>}
        <QCBadge qc={clip.qc} />
      </div>
    </>
  );
}

function StillColumn({
  projectId,
  row,
  busy,
  actions,
}: {
  projectId: number;
  row: SceneRow;
  busy: boolean;
  actions: Actions;
}) {
  const [motion, setMotion] = useState<StillMotion>("push_in");
  const clip = row.clip;
  const blocker = row.video_problem
    ? "Fix the scene length first."
    : !row.keyframe?.approved
      ? "Approve a keyframe first."
      : null;
  return (
    <section className="stack scene-col" aria-label="Still">
      <h4 className="small muted">Still + camera move</h4>
      <ClipPreview projectId={projectId} clip={clip} />
      <div className="row-form">
        <select aria-label="Camera move" value={motion} onChange={(e) => setMotion(e.target.value as StillMotion)}>
          {MOTIONS.map((m) => (
            <option key={m.value} value={m.value}>
              {m.label}
            </option>
          ))}
        </select>
        <button
          className="btn"
          disabled={busy || Boolean(blocker) || actions.renderStill.isPending}
          onClick={() => actions.renderStill.mutate(motion)}
        >
          Render {row.scene.duration_seconds}s still · free
        </button>
        {clip && !clip.approved && (
          <button className="btn primary" onClick={() => actions.approveClip.mutate(clip.version)}>
            Approve v{clip.version}
          </button>
        )}
      </div>
      {blocker && !busy && <p className="muted small">{blocker}</p>}
      <ClipVersions projectId={projectId} row={row} actions={actions} />
    </section>
  );
}

function VideoColumn({
  projectId,
  row,
  board,
  resolution,
  busy,
  actions,
}: {
  projectId: number;
  row: SceneRow;
  board: SceneBoard;
  resolution: Resolution;
  busy: boolean;
  actions: Actions;
}) {
  const clip = row.clip;
  const blocker = videoBlocker(row, board);
  const estimate = (row.generate_seconds ?? 0) * board.prices.video_per_second_usd[resolution];

  return (
    <section className="stack scene-col" aria-label="Video">
      <h4 className="small muted">Video</h4>
      <ClipPreview projectId={projectId} clip={clip} />
      <div className="actions">
        <button
          className="btn"
          disabled={busy || Boolean(blocker) || actions.generateClip.isPending}
          title={blocker ?? undefined}
          onClick={() => actions.generateClip.mutate(resolution)}
        >
          Generate {lengthNote(row)} {resolution === "480p" ? "draft" : "final"} · ~{formatUsd(estimate)}
        </button>
        {clip && !clip.approved && (
          <button className="btn primary" disabled={actions.approveClip.isPending} onClick={() => actions.approveClip.mutate(clip.version)}>
            Approve v{clip.version}
          </button>
        )}
      </div>
      {blocker && !busy && <p className="muted small">{blocker}</p>}
      <ClipVersions projectId={projectId} row={row} actions={actions} />
    </section>
  );
}
