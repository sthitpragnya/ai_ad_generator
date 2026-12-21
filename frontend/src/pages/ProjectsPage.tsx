import { type FormEvent, useState } from "react";
import { Link } from "react-router";

import { useCreateProject, useProjects } from "../api/hooks";

export function ProjectsPage() {
  const [showArchived, setShowArchived] = useState(false);
  const projects = useProjects(showArchived);
  const create = useCreateProject();
  const [name, setName] = useState("");
  const [clientName, setClientName] = useState("");

  function submit(e: FormEvent) {
    e.preventDefault();
    create.mutate(
      { name, client_name: clientName },
      {
        onSuccess: () => {
          setName("");
          setClientName("");
        },
      },
    );
  }

  return (
    <section>
      <div className="page-head">
        <h1>Projects</h1>
        <label className="inline">
          <input
            type="checkbox"
            checked={showArchived}
            onChange={(e) => setShowArchived(e.target.checked)}
          />
          Show archived
        </label>
      </div>

      <form className="card row-form" onSubmit={submit}>
        <input
          placeholder="Project name, e.g. Summer launch"
          required
          maxLength={120}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <input
          placeholder="Client (optional)"
          maxLength={120}
          value={clientName}
          onChange={(e) => setClientName(e.target.value)}
        />
        <button className="btn primary" disabled={create.isPending}>
          New project
        </button>
      </form>
      {create.error && <p className="error">{create.error.message}</p>}

      {projects.isPending && <p className="muted">Loading projects…</p>}
      {projects.error && <p className="error">{projects.error.message}</p>}
      {projects.data?.items.length === 0 && (
        <p className="muted empty">No projects yet. Create one to start an ad.</p>
      )}
      <ul className="grid">
        {projects.data?.items.map((p) => (
          <li key={p.id}>
            <Link to={`/projects/${p.id}`} className="card project-card">
              <strong>{p.name}</strong>
              <span className="muted">{p.client_name || "No client"}</span>
              <span className="muted small">
                {p.archived_at ? "Archived" : `Created ${new Date(p.created_at).toLocaleDateString()}`}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
