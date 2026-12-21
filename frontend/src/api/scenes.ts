import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, apiFetch } from "./client";
import type { Clip, Job, Keyframe, Resolution, SceneBoard, StillMotion } from "./types";

// Under the "studio" prefix so the project socket's invalidation refreshes scenes too.
export const sceneKeys = {
  all: (projectId: number) => ["studio", projectId, "scenes"] as const,
  board: (projectId: number) => ["studio", projectId, "scenes", "board"] as const,
  keyframes: (projectId: number, sceneId: string) =>
    ["studio", projectId, "scenes", sceneId, "keyframes"] as const,
  clips: (projectId: number, sceneId: string) =>
    ["studio", projectId, "scenes", sceneId, "clips"] as const,
};

const scenePath = (projectId: number, sceneId: string) => `/projects/${projectId}/scenes/${sceneId}`;

/** The approved storyboard's scenes; `null` when no storyboard is approved yet (409). */
export function useSceneBoard(projectId: number) {
  return useQuery({
    queryKey: sceneKeys.board(projectId),
    queryFn: async () => {
      try {
        return await apiFetch<SceneBoard>(`/projects/${projectId}/scenes`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) return null;
        throw e;
      }
    },
    // Safety net under the WebSocket while any scene is generating.
    refetchInterval: (query) => (query.state.data?.scenes.some((s) => s.active_job) ? 5_000 : false),
  });
}

export function useKeyframes(projectId: number, sceneId: string, enabled: boolean) {
  return useQuery({
    queryKey: sceneKeys.keyframes(projectId, sceneId),
    queryFn: () => apiFetch<Keyframe[]>(`${scenePath(projectId, sceneId)}/keyframes`),
    enabled,
  });
}

export function useClips(projectId: number, sceneId: string, enabled: boolean) {
  return useQuery({
    queryKey: sceneKeys.clips(projectId, sceneId),
    queryFn: () => apiFetch<Clip[]>(`${scenePath(projectId, sceneId)}/clips`),
    enabled,
  });
}

function useSceneAction<V, R = Job>(projectId: number, request: (vars: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: request,
    onSettled: () => qc.invalidateQueries({ queryKey: sceneKeys.all(projectId) }),
  });
}

export function useSceneActions(projectId: number, sceneId: string) {
  const base = scenePath(projectId, sceneId);
  return {
    generateKeyframe: useSceneAction<void>(projectId, () =>
      apiFetch<Job>(`${base}/keyframes/generate`, { method: "POST" }),
    ),
    refineKeyframe: useSceneAction<{ version: number; instructions: string }>(projectId,
      ({ version, instructions }) =>
        apiFetch<Job>(`${base}/keyframes/${version}/refine`, { method: "POST", body: { instructions } }),
    ),
    uploadKeyframe: useSceneAction<number, Keyframe>(projectId, (assetId) =>
      apiFetch<Keyframe>(`${base}/keyframes/upload`, { method: "POST", body: { asset_id: assetId } }),
    ),
    restoreKeyframe: useSceneAction<number, Keyframe>(projectId, (version) =>
      apiFetch<Keyframe>(`${base}/keyframes/${version}/restore`, { method: "POST" }),
    ),
    approveKeyframe: useSceneAction<number, Keyframe>(projectId, (version) =>
      apiFetch<Keyframe>(`${base}/keyframes/${version}/approve`, { method: "POST" }),
    ),
    generateClip: useSceneAction<Resolution>(projectId, (resolution) =>
      apiFetch<Job>(`${base}/clips/generate`, { method: "POST", body: { resolution } }),
    ),
    renderStill: useSceneAction<StillMotion>(projectId, (motion) =>
      apiFetch<Job>(`${base}/clips/still`, { method: "POST", body: { motion } }),
    ),
    approveClip: useSceneAction<number, Clip>(projectId, (version) =>
      apiFetch<Clip>(`${base}/clips/${version}/approve`, { method: "POST" }),
    ),
  };
}

export function formatUsd(value: number): string {
  return `$${value.toFixed(2)}`;
}
