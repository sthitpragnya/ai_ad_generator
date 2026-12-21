import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, apiFetch } from "./client";
import type {
  Brief,
  BriefInput,
  Concept,
  Job,
  Storyboard,
  StoryboardContent,
  StoryboardMeta,
} from "./types";

export const studioKeys = {
  all: (projectId: number) => ["studio", projectId] as const,
  brief: (projectId: number) => ["studio", projectId, "brief"] as const,
  jobs: (projectId: number) => ["studio", projectId, "jobs"] as const,
  concepts: (projectId: number) => ["studio", projectId, "concepts"] as const,
  storyboards: (projectId: number) => ["studio", projectId, "storyboards"] as const,
  storyboard: (projectId: number, version: number) =>
    ["studio", projectId, "storyboards", version] as const,
};

const base = (projectId: number) => `/projects/${projectId}`;

export function useBrief(projectId: number) {
  return useQuery({
    queryKey: studioKeys.brief(projectId),
    queryFn: async () => {
      try {
        return await apiFetch<Brief>(`${base(projectId)}/brief`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null; // no brief yet
        throw e;
      }
    },
  });
}

export function useSaveBrief(projectId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: BriefInput) =>
      apiFetch<Brief>(`${base(projectId)}/brief`, { method: "PUT", body }),
    onSuccess: (brief) => qc.setQueryData(studioKeys.brief(projectId), brief),
  });
}

/** Recent jobs. Polls every 5s while one is active, as a safety net under the WebSocket. */
export function useJobs(projectId: number) {
  return useQuery({
    queryKey: studioKeys.jobs(projectId),
    queryFn: () => apiFetch<Job[]>(`${base(projectId)}/jobs`),
    refetchInterval: (query) =>
      query.state.data?.some((j) => j.status === "queued" || j.status === "running")
        ? 5_000
        : false,
  });
}

export function activeJob(jobs: Job[] | undefined): Job | undefined {
  return jobs?.find((j) => j.status === "queued" || j.status === "running");
}

function useStartJob<V>(projectId: number, path: (vars: V) => string, body?: (vars: V) => unknown) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (vars: V) =>
      apiFetch<Job>(path(vars), { method: "POST", body: body ? body(vars) : undefined }),
    onSuccess: () => qc.invalidateQueries({ queryKey: studioKeys.jobs(projectId) }),
  });
}

export function useGenerateConcepts(projectId: number) {
  return useStartJob<void>(projectId, () => `${base(projectId)}/concepts/generate`);
}

export function useStoryboardFromConcept(projectId: number) {
  return useStartJob<number>(projectId, (conceptId) => `${base(projectId)}/concepts/${conceptId}/storyboard`);
}

export function useRefineStoryboard(projectId: number) {
  return useStartJob<{ version: number; instructions: string; scene_ids: string[] }>(
    projectId,
    ({ version }) => `${base(projectId)}/storyboards/${version}/refine`,
    ({ instructions, scene_ids }) => ({ instructions, scene_ids }),
  );
}

export function useConcepts(projectId: number) {
  return useQuery({
    queryKey: studioKeys.concepts(projectId),
    queryFn: () => apiFetch<Concept[]>(`${base(projectId)}/concepts`),
  });
}

export function useStoryboards(projectId: number) {
  return useQuery({
    queryKey: studioKeys.storyboards(projectId),
    queryFn: () => apiFetch<StoryboardMeta[]>(`${base(projectId)}/storyboards`),
  });
}

export function useStoryboard(projectId: number, version: number | null) {
  return useQuery({
    queryKey: studioKeys.storyboard(projectId, version ?? 0),
    queryFn: () => apiFetch<Storyboard>(`${base(projectId)}/storyboards/${version}`),
    enabled: version !== null,
    staleTime: Infinity, // versions are immutable
  });
}

function useNewVersion<V>(projectId: number, request: (vars: V) => Promise<Storyboard>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: request,
    onSuccess: (board) => {
      qc.setQueryData(studioKeys.storyboard(projectId, board.version), board);
      qc.invalidateQueries({ queryKey: studioKeys.storyboards(projectId), exact: true });
    },
  });
}

export function useSaveStoryboard(projectId: number) {
  return useNewVersion(
    projectId,
    (body: { base_version: number; content: StoryboardContent; note: string }) =>
      apiFetch<Storyboard>(`${base(projectId)}/storyboards`, { method: "POST", body }),
  );
}

export function useRestoreStoryboard(projectId: number) {
  return useNewVersion(projectId, (version: number) =>
    apiFetch<Storyboard>(`${base(projectId)}/storyboards/${version}/restore`, { method: "POST" }),
  );
}

export function useApproveStoryboard(projectId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (version: number) =>
      apiFetch<StoryboardMeta>(`${base(projectId)}/storyboards/${version}/approve`, {
        method: "POST",
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: studioKeys.storyboards(projectId), exact: true }),
  });
}
