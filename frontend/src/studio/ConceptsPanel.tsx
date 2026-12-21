import { activeJob, useBrief, useConcepts, useGenerateConcepts, useJobs, useStoryboardFromConcept } from "../api/studio";
import type { Concept } from "../api/types";

function groupByBatch(concepts: Concept[]): Concept[][] {
  const batches = new Map<number, Concept[]>();
  for (const c of concepts) batches.set(c.job_id, [...(batches.get(c.job_id) ?? []), c]);
  return [...batches.values()];
}

export function ConceptsPanel({
  projectId,
  onNeedBrief,
}: {
  projectId: number;
  onNeedBrief: () => void;
}) {
  const brief = useBrief(projectId);
  const concepts = useConcepts(projectId);
  const jobs = useJobs(projectId);
  const generate = useGenerateConcepts(projectId);
  const build = useStoryboardFromConcept(projectId);
  const busy = Boolean(activeJob(jobs.data)) || generate.isPending || build.isPending;

  if (brief.isPending || concepts.isPending) return <p className="muted">Loading…</p>;
  if (!brief.data) {
    return (
      <div className="card">
        <p>Concepts are generated from the brief.</p>
        <button className="btn primary" onClick={onNeedBrief}>
          Write the brief
        </button>
      </div>
    );
  }

  const batches = groupByBatch(concepts.data ?? []);
  return (
    <div className="stack">
      <div className="actions">
        <button className="btn primary" disabled={busy} onClick={() => generate.mutate()}>
          {batches.length ? "Generate more concepts" : "Generate concepts"}
        </button>
        {(generate.error || build.error) && (
          <span className="error small">{(generate.error ?? build.error)?.message}</span>
        )}
      </div>
      {batches.length === 0 && <p className="muted empty">No concepts yet.</p>}
      {batches.map((batch, i) => (
        <section key={batch[0].job_id} aria-label={`Concept batch ${batches.length - i}`}>
          <h3 className="muted small">
            Batch {batches.length - i} · {new Date(batch[0].created_at).toLocaleString()}
          </h3>
          <ul className="grid concepts">
            {batch.map((c) => (
              <li key={c.id} className="card concept-card">
                <strong>{c.title}</strong>
                <p>
                  <span className="label">Hook</span> {c.hook}
                </p>
                <p>{c.angle}</p>
                <p className="muted small">
                  {c.emotion && <>Emotion: {c.emotion} · </>}
                  {c.cta && <>CTA: {c.cta}</>}
                </p>
                {c.rationale && <p className="muted small">{c.rationale}</p>}
                <button
                  className="btn"
                  disabled={busy}
                  onClick={() => build.mutate(c.id)}
                  aria-label={`Build storyboard from ${c.title}`}
                >
                  Build storyboard
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
