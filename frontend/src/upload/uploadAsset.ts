import { apiFetch } from "../api/client";
import type { Asset, AssetKind } from "../api/types";

interface StartUploadResponse {
  asset: Asset;
  upload_url: string;
}

export interface UploadOptions {
  kind?: AssetKind;
  onProgress?: (fraction: number) => void;
}

/** PUT the file straight to Azure Blob Storage via its SAS URL (bytes never touch Django). */
function putToStorage(url: string, file: File, onProgress?: (f: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    xhr.setRequestHeader("x-ms-blob-type", "BlockBlob");
    xhr.setRequestHeader("Content-Type", file.type);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress?.(e.loaded / e.total);
    };
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new Error(`Upload failed (storage returned ${xhr.status}).`));
    xhr.onerror = () => reject(new Error("Upload failed (network error)."));
    xhr.send(file);
  });
}

/** start → PUT to storage → complete. Resolves with the validated (ready) asset. */
export async function uploadAsset(
  projectId: number,
  file: File,
  { kind, onProgress }: UploadOptions = {},
): Promise<Asset> {
  const started = await apiFetch<StartUploadResponse>(`/projects/${projectId}/assets/uploads`, {
    method: "POST",
    body: {
      filename: file.name,
      content_type: file.type,
      size: file.size,
      ...(kind ? { kind } : {}),
    },
  });
  await putToStorage(started.upload_url, file, onProgress);
  return apiFetch<Asset>(`/projects/${projectId}/assets/${started.asset.id}/complete`, {
    method: "POST",
  });
}
