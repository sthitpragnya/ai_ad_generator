import { type FormEvent, useEffect, useState } from "react";

import { useBrief, useSaveBrief } from "../api/studio";
import type { BriefInput } from "../api/types";

const EMPTY: BriefInput = {
  objective: "",
  audience: "",
  platform: "",
  duration_seconds: 30,
  key_message: "",
  cta: "",
  mandatory_points: [],
  notes: "",
};

export function BriefForm({ projectId, onSaved }: { projectId: number; onSaved?: () => void }) {
  const brief = useBrief(projectId);
  const save = useSaveBrief(projectId);
  const [form, setForm] = useState<BriefInput>(EMPTY);
  const [points, setPoints] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (brief.data) {
      const { updated_at: _ignored, ...rest } = brief.data;
      setForm(rest);
      setPoints(rest.mandatory_points.join("\n"));
    }
  }, [brief.data]);

  if (brief.isPending) return <p className="muted">Loading brief…</p>;
  if (brief.error) return <p className="error">{brief.error.message}</p>;

  const set = (change: Partial<BriefInput>) => {
    setSaved(false);
    setForm((f) => ({ ...f, ...change }));
  };

  function submit(e: FormEvent) {
    e.preventDefault();
    const mandatory_points = points
      .split("\n")
      .map((p) => p.trim())
      .filter(Boolean);
    save.mutate(
      { ...form, mandatory_points },
      {
        onSuccess: () => {
          setSaved(true);
          onSaved?.();
        },
      },
    );
  }

  return (
    <form className="card stack" onSubmit={submit}>
      {!brief.data && (
        <p className="muted small">
          Start here: the brief is what concepts and storyboards are generated from.
        </p>
      )}
      <label>
        Objective *
        <textarea
          rows={3}
          required
          maxLength={2000}
          placeholder="What should this ad achieve?"
          value={form.objective}
          onChange={(e) => set({ objective: e.target.value })}
        />
      </label>
      <div className="two-col">
        <label>
          Audience
          <input
            maxLength={500}
            value={form.audience}
            onChange={(e) => set({ audience: e.target.value })}
          />
        </label>
        <label>
          Platform
          <input
            maxLength={60}
            placeholder="e.g. TikTok, Reels"
            value={form.platform}
            onChange={(e) => set({ platform: e.target.value })}
          />
        </label>
        <label>
          Duration (seconds) *
          <input
            type="number"
            min={5}
            max={120}
            required
            value={form.duration_seconds}
            onChange={(e) => set({ duration_seconds: Number(e.target.value) })}
          />
        </label>
        <label>
          Call to action
          <input maxLength={200} value={form.cta} onChange={(e) => set({ cta: e.target.value })} />
        </label>
      </div>
      <label>
        Key message
        <input
          maxLength={500}
          value={form.key_message}
          onChange={(e) => set({ key_message: e.target.value })}
        />
      </label>
      <label>
        Must-include points (one per line)
        <textarea
          rows={3}
          value={points}
          onChange={(e) => {
            setSaved(false);
            setPoints(e.target.value);
          }}
        />
      </label>
      <label>
        Notes
        <textarea
          rows={2}
          maxLength={2000}
          value={form.notes}
          onChange={(e) => set({ notes: e.target.value })}
        />
      </label>
      {save.error && <p className="error">{save.error.message}</p>}
      <div className="actions">
        <button className="btn primary" disabled={save.isPending}>
          Save brief
        </button>
        {saved && <span className="ok small">Saved</span>}
      </div>
    </form>
  );
}
