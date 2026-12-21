import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, apiFetch } from "./client";
import { studioKeys } from "./studio";
import type { Job, RenderPlan, RenderSettings, RenderVersion } from "./types";

// Under the "studio" prefix so the project socket's invalidation refreshes renders too.
export const renderKeys = {
  all: (projectId: number) => ["studio", projectId, "renders"] as const,
  plan: (projectId: number) => ["studio", projectId, "renders", "plan"] as const,
  list: (projectId: number) => ["studio", projectId, "renders", "list"] as const,
};

/** Readiness + settings + estimated timeline; `null` when no storyboard is approved (409). */
export function useRenderPlan(projectId: number) {
  return useQuery({
    queryKey: renderKeys.plan(projectId),
    queryFn: async () => {
      try {
        return await apiFetch<RenderPlan>(`/projects/${projectId}/renders/plan`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) return null;
        throw e;
      }
    },
  });
}

export function useRenders(projectId: number) {
  return useQuery({
    queryKey: renderKeys.list(projectId),
    queryFn: () => apiFetch<RenderVersion[]>(`/projects/${projectId}/renders`),
  });
}

export function useSaveRenderSettings(projectId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (settings: RenderSettings) =>
      apiFetch<RenderSettings>(`/projects/${projectId}/render-settings`, {
        method: "PUT",
        body: settings,
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: renderKeys.plan(projectId) }),
  });
}

export function useStartRender(projectId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch<Job>(`/projects/${projectId}/renders`, { method: "POST" }),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: studioKeys.jobs(projectId) });
      qc.invalidateQueries({ queryKey: renderKeys.all(projectId) });
    },
  });
}

export function useMarkFinal(projectId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (version: number) =>
      apiFetch<RenderVersion>(`/projects/${projectId}/renders/${version}/final`, { method: "POST" }),
    onSettled: () => qc.invalidateQueries({ queryKey: renderKeys.list(projectId) }),
  });
}

export function useAssetDownloadUrl(projectId: number, assetId: number) {
  return useQuery({
    queryKey: ["asset-url", projectId, assetId],
    queryFn: () =>
      apiFetch<{ url: string }>(`/projects/${projectId}/assets/${assetId}/download`).then((r) => r.url),
    staleTime: 5 * 60_000,
  });
}
