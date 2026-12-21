import { type FormEvent, useEffect, useState } from "react";

import { useAssets, useBrandKit, useSaveBrandKit } from "../api/hooks";
import type { BrandKitInput } from "../api/types";
import { AssetPreview } from "./AssetPreview";

/** "#a1b2c3", "a1b2c3" or " #A1B2C3 " → "#A1B2C3"; anything else → null. */
export function normalizeHex(raw: string): string | null {
  const value = raw.trim();
  const withHash = value.startsWith("#") ? value : `#${value}`;
  return /^#[0-9a-fA-F]{6}$/.test(withHash) ? withHash.toUpperCase() : null;
}

const EMPTY: BrandKitInput = {
  product_url: null,
  colors: [],
  claims: [],
  tone_notes: "",
  logo_asset_id: null,
  reference_asset_ids: [],
  logo_as_reference: false,
};

const MAX_REFERENCES = 4;

export function BrandKitForm({ projectId }: { projectId: number }) {
  const kit = useBrandKit(projectId);
  const save = useSaveBrandKit(projectId);
  const images = useAssets(projectId);
  const [form, setForm] = useState<BrandKitInput>(EMPTY);
  const [newClaim, setNewClaim] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (kit.data) {
      const { updated_at: _ignored, ...rest } = kit.data;
      setForm(rest);
    }
  }, [kit.data]);

  if (kit.isPending) return <p className="muted">Loading brand kit…</p>;
  if (kit.error) return <p className="error">{kit.error.message}</p>;

  const logoChoices = (images.data?.items ?? []).filter(
    (a) => a.status === "ready" && (a.kind === "logo" || a.kind === "image"),
  );
  const referenceChoices = (images.data?.items ?? []).filter(
    (a) => a.status === "ready" && a.kind === "image",
  );
  const invalidColours = form.colors.filter((c) => normalizeHex(c) === null).length;
  const setColour = (i: number, value: string) =>
    set({ colors: form.colors.map((x, j) => (j === i ? value : x)) });
  const set = (change: Partial<BrandKitInput>) => {
    setSaved(false);
    setForm((f) => ({ ...f, ...change }));
  };

  function submit(e: FormEvent) {
    e.preventDefault();
    save.mutate(
      {
        ...form,
        product_url: form.product_url?.trim() || null,
        colors: form.colors.map((c) => normalizeHex(c) as string),
      },
      { onSuccess: () => setSaved(true) },
    );
  }

  return (
    <form className="card stack" onSubmit={submit}>
      <label>
        Product URL
        <input
          type="url"
          placeholder="https://"
          value={form.product_url ?? ""}
          onChange={(e) => set({ product_url: e.target.value })}
        />
      </label>

      <fieldset>
        <legend>Brand colours</legend>
        <div className="swatches">
          {form.colors.map((c, i) => (
            <div key={i} className={`swatch ${normalizeHex(c) ? "" : "invalid"}`}>
              <input
                type="color"
                aria-label={`Colour ${i + 1}`}
                value={(normalizeHex(c) ?? "#000000").toLowerCase()}
                onChange={(e) => setColour(i, e.target.value)}
              />
              <input
                type="text"
                className="hex-input"
                aria-label={`Colour ${i + 1} hex code`}
                aria-invalid={normalizeHex(c) === null}
                placeholder="#RRGGBB"
                maxLength={7}
                spellCheck={false}
                value={c}
                onChange={(e) => setColour(i, e.target.value)}
                onBlur={() => {
                  const normalized = normalizeHex(c);
                  if (normalized && normalized !== c) setColour(i, normalized);
                }}
              />
              <button
                type="button"
                className="btn ghost small"
                aria-label={`Remove ${c}`}
                onClick={() => set({ colors: form.colors.filter((_, j) => j !== i) })}
              >
                ×
              </button>
            </div>
          ))}
          {form.colors.length < 12 && (
            <button
              type="button"
              className="btn ghost small"
              onClick={() => set({ colors: [...form.colors, "#000000"] })}
            >
              + Add colour
            </button>
          )}
        </div>
      </fieldset>

      <fieldset>
        <legend>Claims</legend>
        <ul className="claims">
          {form.claims.map((c, i) => (
            <li key={i}>
              <span>{c}</span>
              <button
                type="button"
                className="btn ghost small"
                aria-label={`Remove claim ${c}`}
                onClick={() => set({ claims: form.claims.filter((_, j) => j !== i) })}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
        <div className="row-form">
          <input
            placeholder="e.g. Ships in 24 hours"
            maxLength={200}
            value={newClaim}
            onChange={(e) => setNewClaim(e.target.value)}
          />
          <button
            type="button"
            className="btn ghost"
            disabled={!newClaim.trim() || form.claims.length >= 20}
            onClick={() => {
              set({ claims: [...form.claims, newClaim.trim()] });
              setNewClaim("");
            }}
          >
            Add claim
          </button>
        </div>
      </fieldset>

      <label>
        Tone notes
        <textarea
          rows={3}
          maxLength={2000}
          value={form.tone_notes}
          onChange={(e) => set({ tone_notes: e.target.value })}
        />
      </label>

      <fieldset>
        <legend>Logo</legend>
        {logoChoices.length === 0 ? (
          <p className="muted small">Upload a logo or image in the Assets tab to choose it here.</p>
        ) : (
          <div className="logo-choices">
            <label className="logo-choice">
              <input
                type="radio"
                name="logo"
                checked={form.logo_asset_id === null}
                onChange={() => set({ logo_asset_id: null })}
              />
              <span className="muted">None</span>
            </label>
            {logoChoices.map((a) => (
              <label key={a.id} className="logo-choice">
                <input
                  type="radio"
                  name="logo"
                  checked={form.logo_asset_id === a.id}
                  onChange={() => set({ logo_asset_id: a.id })}
                />
                <AssetPreview projectId={projectId} asset={a} />
              </label>
            ))}
          </div>
        )}
      </fieldset>

      <fieldset>
        <legend>Product reference images</legend>
        <p className="muted small">
          Up to {MAX_REFERENCES} photos of the product. Every keyframe uses them so the product looks the
          same in each scene.
        </p>
        {referenceChoices.length === 0 ? (
          <p className="muted small">Upload product photos in the Assets tab to choose them here.</p>
        ) : (
          <div className="logo-choices">
            {referenceChoices.map((a) => {
              const checked = form.reference_asset_ids.includes(a.id);
              return (
                <label key={a.id} className="logo-choice">
                  <input
                    type="checkbox"
                    aria-label={`Use ${a.original_filename} as a product reference`}
                    checked={checked}
                    disabled={!checked && form.reference_asset_ids.length >= MAX_REFERENCES}
                    onChange={() =>
                      set({
                        reference_asset_ids: checked
                          ? form.reference_asset_ids.filter((id) => id !== a.id)
                          : [...form.reference_asset_ids, a.id],
                      })
                    }
                  />
                  <AssetPreview projectId={projectId} asset={a} />
                </label>
              );
            })}
          </div>
        )}
        <label className="inline">
          <input
            type="checkbox"
            checked={form.logo_as_reference}
            disabled={form.logo_asset_id === null}
            onChange={(e) => set({ logo_as_reference: e.target.checked })}
          />
          Also use the logo as a reference (it is still never drawn into keyframes)
        </label>
      </fieldset>

      {invalidColours > 0 && (
        <p className="error small" role="alert">
          Fix the highlighted colour code{invalidColours > 1 ? "s" : ""} (#RRGGBB) to save.
        </p>
      )}
      {save.error && <p className="error">{save.error.message}</p>}
      <div className="actions">
        <button className="btn primary" disabled={save.isPending || invalidColours > 0}>
          Save brand kit
        </button>
        {saved && <span className="ok small">Saved</span>}
      </div>
    </form>
  );
}
