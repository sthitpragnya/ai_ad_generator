import { useQueryClient } from "@tanstack/react-query";
import { type DragEvent, useRef, useState } from "react";

import { useAssets, useDeleteAsset } from "../api/hooks";
import type { AssetKind } from "../api/types";
import { uploadAsset } from "../upload/uploadAsset";
import { AssetPreview } from "./AssetPreview";

const ACCEPT = "image/png,image/jpeg,image/webp,video/mp4,video/quicktime,audio/mpeg,audio/wav";
const FILTERS: Array<{ value: AssetKind | undefined; label: string }> = [
  { value: undefined, label: "All" },
  { value: "image", label: "Images" },
  { value: "logo", label: "Logos" },
  { value: "video", label: "Video" },
  { value: "audio", label: "Audio" },
];

interface UploadRow {
  id: string;
  name: string;
  progress: number;
  error?: string;
  done?: boolean;
}

function formatBytes(n: number) {
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function AssetsPanel({ projectId }: { projectId: number }) {
  const [filter, setFilter] = useState<AssetKind | undefined>();
  const [asLogo, setAsLogo] = useState(false);
  const [uploads, setUploads] = useState<UploadRow[]>([]);
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const assets = useAssets(projectId, filter);
  const remove = useDeleteAsset(projectId);
  const qc = useQueryClient();

  function patch(id: string, change: Partial<UploadRow>) {
    setUploads((rows) => rows.map((r) => (r.id === id ? { ...r, ...change } : r)));
  }

  async function handleFiles(files: FileList | null) {
    if (!files) return;
    for (const file of Array.from(files)) {
      const id = crypto.randomUUID();
      setUploads((rows) => [{ id, name: file.name, progress: 0 }, ...rows]);
      const kind = asLogo && file.type.startsWith("image/") ? "logo" : undefined;
      try {
        await uploadAsset(projectId, file, { kind, onProgress: (p) => patch(id, { progress: p }) });
        patch(id, { progress: 1, done: true });
      } catch (err) {
        patch(id, { error: err instanceof Error ? err.message : "Upload failed." });
      } finally {
        qc.invalidateQueries({ queryKey: ["assets", projectId] });
      }
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    void handleFiles(e.dataTransfer.files);
  }

  return (
    <div className="stack">
      <div
        className={`dropzone ${dragging ? "dragging" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => inputRef.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => e.key === "Enter" && inputRef.current?.click()}
      >
        <strong>Drop images, footage or audio here</strong>
        <span className="muted small">PNG, JPEG, WebP · MP4, MOV · MP3, WAV</span>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPT}
          hidden
          onChange={(e) => {
            void handleFiles(e.target.files);
            e.target.value = "";
          }}
        />
      </div>
      <label className="inline">
        <input type="checkbox" checked={asLogo} onChange={(e) => setAsLogo(e.target.checked)} />
        Upload images as logos
      </label>

      {uploads.length > 0 && (
        <ul className="uploads">
          {uploads.map((u) => (
            <li key={u.id}>
              <span>{u.name}</span>
              {u.error ? (
                <span className="error small">{u.error}</span>
              ) : (
                <progress value={u.progress} max={1} aria-label={`Uploading ${u.name}`} />
              )}
              {u.done && <span className="ok small">Ready</span>}
            </li>
          ))}
        </ul>
      )}

      <div className="filters" role="group" aria-label="Filter by kind">
        {FILTERS.map((f) => (
          <button
            key={f.label}
            className={`chip ${filter === f.value ? "active" : ""}`}
            onClick={() => setFilter(f.value)}
          >
            {f.label}
          </button>
        ))}
      </div>

      {assets.isPending && <p className="muted">Loading assets…</p>}
      {assets.error && <p className="error">{assets.error.message}</p>}
      {remove.error && <p className="error">{remove.error.message}</p>}
      {assets.data?.items.length === 0 && <p className="muted empty">No assets in this project yet.</p>}
      <ul className="grid">
        {assets.data?.items.map((a) => (
          <li key={a.id} className="card asset-card">
            <AssetPreview projectId={projectId} asset={a} />
            <div className="asset-meta">
              <strong title={a.original_filename}>{a.original_filename}</strong>
              <span className="muted small">
                {a.kind} · {formatBytes(a.size_bytes)}
              </span>
            </div>
            <button
              className="btn ghost danger small"
              disabled={remove.isPending}
              onClick={() => {
                if (confirm(`Delete ${a.original_filename}?`)) remove.mutate(a.id);
              }}
            >
              Delete
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
