import { useState } from "react";
import { Link, useParams } from "react-router";

import { useArchiveProject, useProject, useUpdateProject } from "../api/hooks";
import { useJobs } from "../api/studio";
import { AssetsPanel } from "../components/AssetsPanel";
import { BrandKitForm } from "../components/BrandKitForm";
import { useProjectSocket } from "../realtime/useProjectSocket";
import { FinalAdPanel } from "../renders/FinalAdPanel";
import { ScenesPanel } from "../scenes/ScenesPanel";
import { BriefForm } from "../studio/BriefForm";
import { ConceptsPanel } from "../studio/ConceptsPanel";
import { JobBanner } from "../studio/JobBanner";
import { StageIndicator } from "../studio/StageIndicator";
import { StoryboardPanel } from "../studio/StoryboardPanel";

type Tab = "brief" | "concepts" | "storyboard" | "scenes" | "final" | "brand" | "assets";

const TABS: { id: Tab; label: string }[] = [
  { id: "brief", label: "Brief" },
  { id: "concepts", label: "Concepts" },
  { id: "storyboard", label: "Storyboard" },
  { id: "scenes", label: "Scenes" },
  { id: "final", label: "Final ad" },
  { id: "brand", label: "Brand kit" },
  { id: "assets", label: "Assets" },
];

export function ProjectDetailPage() {
  const projectId = Number(useParams().projectId);
  const project = useProject(projectId);
  const update = useUpdateProject(projectId);
  const archive = useArchiveProject(projectId);
  const [tab, setTab] = useState<Tab>("brief");
  const socket = useProjectSocket(projectId);
  const jobs = useJobs(projectId);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");

  if (project.isPending) return <p className="muted">Loading…</p>;
  if (project.error) return <p className="error">{project.error.message}</p>;
  const p = project.data;

  return (
    <section>
      <Link to="/" className="muted small">
        ← All projects
      </Link>
      <div className="page-head">
        {editing ? (
          <form
            className="row-form"
            onSubmit={(e) => {
              e.preventDefault();
              update.mutate({ name }, { onSuccess: () => setEditing(false) });
            }}
          >
            <input value={name} maxLength={120} required onChange={(e) => setName(e.target.value)} />
            <button className="btn primary" disabled={update.isPending}>
              Save
            </button>
            <button type="button" className="btn ghost" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </form>
        ) : (
          <h1>
            {p.name}
            {p.archived_at && <span className="badge">Archived</span>}
          </h1>
        )}
        <div className="actions">
          {!editing && (
            <button
              className="btn ghost"
              onClick={() => {
                setName(p.name);
                setEditing(true);
              }}
            >
              Rename
            </button>
          )}
          {!p.archived_at && (
            <button
              className="btn ghost danger"
              disabled={archive.isPending}
              onClick={() => {
                if (confirm(`Archive “${p.name}”?`)) archive.mutate();
              }}
            >
              Archive
            </button>
          )}
        </div>
      </div>
      {p.client_name && <p className="muted">Client: {p.client_name}</p>}
      <div className="status-row">
        <StageIndicator projectId={projectId} />
        <span className={`live ${socket}`} title="Live updates">
          {socket === "open" ? "● Live" : socket === "connecting" ? "○ Connecting" : "○ Offline"}
        </span>
      </div>
      <JobBanner jobs={jobs.data} />

      <nav className="tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </nav>
      {tab === "brief" && <BriefForm projectId={projectId} onSaved={() => setTab("concepts")} />}
      {tab === "concepts" && (
        <ConceptsPanel projectId={projectId} onNeedBrief={() => setTab("brief")} />
      )}
      {tab === "storyboard" && (
        <StoryboardPanel projectId={projectId} onNeedConcept={() => setTab("concepts")} />
      )}
      {tab === "scenes" && (
        <ScenesPanel projectId={projectId} onNeedStoryboard={() => setTab("storyboard")} />
      )}
      {tab === "final" && (
        <FinalAdPanel
          projectId={projectId}
          onNeedStoryboard={() => setTab("storyboard")}
          onNeedScenes={() => setTab("scenes")}
        />
      )}
      {tab === "brand" && <BrandKitForm projectId={projectId} />}
      {tab === "assets" && <AssetsPanel projectId={projectId} />}
    </section>
  );
}
