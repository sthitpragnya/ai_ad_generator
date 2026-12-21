import type { Job } from "../api/types";

const LABEL: Record<Job["kind"], string> = {
  concepts: "Generating concepts",
  storyboard: "Writing the storyboard",
  refine: "Refining the storyboard",
  keyframe: "Generating a keyframe",
  keyframe_refine: "Refining a keyframe",
  video: "Generating a clip",
  still: "Rendering a still",
  render: "Rendering the final ad",
};

/** Status of the most recent storyboard-level job (newest first). Scene jobs show on their
 *  scene card instead, since several scenes can generate at once. */
export function JobBanner({ jobs }: { jobs: Job[] | undefined }) {
  const latest = jobs?.find((j) => !j.scene_id);
  if (!latest) return null;
  if (latest.status === "queued" || latest.status === "running") {
    return (
      <div className="banner info" role="status">
        <span className="spinner" aria-hidden /> {LABEL[latest.kind]}…
        {latest.status === "queued" && <span className="muted small"> (queued)</span>}
      </div>
    );
  }
  if (latest.status === "failed") {
    const filtered = latest.error_code === "content_filtered";
    return (
      <div className="banner error" role="alert">
        <strong>{LABEL[latest.kind]} failed.</strong>{" "}
        {filtered
          ? "The AI provider's content filter blocked this request. Rephrase the brief or instructions and try again."
          : latest.error_message || "Please try again."}
      </div>
    );
  }
  return null;
}
