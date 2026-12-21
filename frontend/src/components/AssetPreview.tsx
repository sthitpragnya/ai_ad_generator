import { useAssetUrl } from "../api/hooks";
import type { Asset } from "../api/types";

export function AssetPreview({ projectId, asset }: { projectId: number; asset: Asset }) {
  const url = useAssetUrl(projectId, asset);

  if (asset.status !== "ready") {
    return <div className={`preview placeholder ${asset.status}`}>{asset.status}</div>;
  }
  if (!url.data) return <div className="preview placeholder">…</div>;
  if (asset.kind === "video") return <video className="preview" src={url.data} controls preload="metadata" />;
  if (asset.kind === "audio") return <audio className="preview-audio" src={url.data} controls preload="none" />;
  return <img className="preview" src={url.data} alt={asset.original_filename} loading="lazy" />;
}
