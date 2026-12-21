import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, apiFetch } from "./client";
import type { Asset, AssetKind, BrandKit, BrandKitInput, Me, Page, Project } from "./types";

export const keys = {
  me: ["me"] as const,
  projects: (archived: boolean) => ["projects", { archived }] as const,
  project: (id: number) => ["project", id] as const,
  brandKit: (id: number) => ["brand-kit", id] as const,
  assets: (id: number, kind?: AssetKind) => ["assets", id, kind ?? "all"] as const,
};

export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: () => apiFetch<Me>("/auth/me"),
    retry: (count, error) => !(error instanceof ApiError && error.status === 401) && count < 2,
    staleTime: 60_000,
  });
}

export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { email: string; password: string }) =>
      apiFetch<Me>("/auth/login", { method: "POST", body }),
    onSuccess: (me) => qc.setQueryData(keys.me, me),
  });
}

export function useRegister() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { email: string; password: string }) =>
      apiFetch<Me>("/auth/register", { method: "POST", body }),
    onSuccess: (me) => qc.setQueryData(keys.me, me),
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch("/auth/logout", { method: "POST" }),
    onSettled: () => qc.clear(),
  });
}

export function useProjects(includeArchived = false) {
  return useQuery({
    queryKey: keys.projects(includeArchived),
    queryFn: () =>
      apiFetch<Page<Project>>(`/projects${includeArchived ? "?include_archived=true" : ""}`),
  });
}

export function useProject(id: number) {
  return useQuery({ queryKey: keys.project(id), queryFn: () => apiFetch<Project>(`/projects/${id}`) });
}

export function useCreateProject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { name: string; client_name?: string }) =>
      apiFetch<Project>("/projects", { method: "POST", body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["projects"] }),
  });
}

export function useUpdateProject(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<Pick<Project, "name" | "client_name" | "description">>) =>
      apiFetch<Project>(`/projects/${id}`, { method: "PATCH", body }),
    onSuccess: (project) => {
      qc.setQueryData(keys.project(id), project);
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

export function useArchiveProject(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch<Project>(`/projects/${id}/archive`, { method: "POST" }),
    onSuccess: (project) => {
      qc.setQueryData(keys.project(id), project);
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

export function useBrandKit(projectId: number) {
  return useQuery({
    queryKey: keys.brandKit(projectId),
    queryFn: () => apiFetch<BrandKit>(`/projects/${projectId}/brand-kit`),
  });
}

export function useSaveBrandKit(projectId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: BrandKitInput) =>
      apiFetch<BrandKit>(`/projects/${projectId}/brand-kit`, { method: "PUT", body }),
    onSuccess: (kit) => qc.setQueryData(keys.brandKit(projectId), kit),
  });
}

export function useAssets(projectId: number, kind?: AssetKind) {
  return useQuery({
    queryKey: keys.assets(projectId, kind),
    queryFn: () =>
      apiFetch<Page<Asset>>(`/projects/${projectId}/assets?limit=100${kind ? `&kind=${kind}` : ""}`),
  });
}

export function useDeleteAsset(projectId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (assetId: number) =>
      apiFetch(`/projects/${projectId}/assets/${assetId}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["assets", projectId] }),
  });
}

export function useAssetUrl(projectId: number, asset: Asset) {
  return useQuery({
    queryKey: ["asset-url", projectId, asset.id],
    queryFn: () =>
      apiFetch<{ url: string }>(`/projects/${projectId}/assets/${asset.id}/download`).then(
        (r) => r.url,
      ),
    enabled: asset.status === "ready",
    staleTime: 5 * 60_000, // SAS URLs live 10 minutes server-side
  });
}
