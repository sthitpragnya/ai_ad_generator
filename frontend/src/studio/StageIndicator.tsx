import { useRenders } from "../api/renders";
import { useBrief, useConcepts, useStoryboards } from "../api/studio";

export function StageIndicator({ projectId }: { projectId: number }) {
  const brief = useBrief(projectId);
  const concepts = useConcepts(projectId);
  const boards = useStoryboards(projectId);
  const latest = boards.data?.[0];
  const approved = boards.data?.find((b) => b.approved);
  const renders = useRenders(projectId);
  const final = renders.data?.find((r) => r.final);

  const steps = [
    { label: "Brief", done: Boolean(brief.data) },
    { label: concepts.data?.length ? `${concepts.data.length} concepts` : "Concepts", done: Boolean(concepts.data?.length) },
    { label: latest ? `Storyboard v${latest.version}` : "Storyboard", done: Boolean(latest) },
    { label: approved ? `Approved v${approved.version}` : "Approved", done: Boolean(approved) },
    { label: final ? `Final ad v${final.version}` : "Final ad", done: Boolean(final) },
  ];
  return (
    <ol className="stages" aria-label="Progress">
      {steps.map((s) => (
        <li key={s.label} className={s.done ? "done" : ""}>
          {s.done ? "✓ " : ""}
          {s.label}
        </li>
      ))}
    </ol>
  );
}
