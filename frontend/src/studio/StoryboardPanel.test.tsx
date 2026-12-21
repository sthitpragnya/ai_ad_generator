import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Storyboard, StoryboardMeta } from "../api/types";
import { StoryboardPanel } from "./StoryboardPanel";
import { mockApi, renderWithQuery, sentBody } from "./testing";

const scene = (id: string, vo: string) => ({
  scene_id: id,
  duration_seconds: 15,
  shot_prompt: `Shot ${id}`,
  camera: "",
  vo_line: vo,
  on_screen_text: "",
  generation_mode: "image_to_video" as const,
  asset_id: null,
});

function meta(version: number, extra: Partial<StoryboardMeta> = {}): StoryboardMeta {
  return {
    id: version,
    version,
    source: version === 1 ? "generated" : "edited",
    parent_version: version === 1 ? null : version - 1,
    concept_id: 1,
    concept_title: "Beach day",
    note: "",
    approved: false,
    approved_at: null,
    scene_count: 2,
    total_seconds: 30,
    created_at: "2026-11-03T10:00:00Z",
    ...extra,
  };
}

function board(version: number, title: string): Storyboard {
  return {
    ...meta(version),
    content: { title, scenes: [scene("a", "Hi"), scene("b", "Bye")] },
    duration_warning: null,
  };
}

function api(extra: Parameters<typeof mockApi>[0] = []) {
  return mockApi([
    ...extra,
    ["GET", "/projects/1/storyboards", [meta(2), meta(1, { approved: true })]],
    ["GET", "/projects/1/storyboards/2", board(2, "Latest board")],
    ["GET", "/projects/1/storyboards/1", board(1, "First board")],
    ["GET", "/projects/1/brief", { objective: "x", duration_seconds: 30 }],
    ["GET", "/projects/1/jobs", []],
    ["GET", "/projects/1/assets", { items: [], count: 0 }],
  ]);
}

it("saves an edit of the latest version as a new version based on it", async () => {
  const fetchMock = api([["POST", "/projects/1/storyboards", board(3, "Edited"), 201]]);
  renderWithQuery(<StoryboardPanel projectId={1} onNeedConcept={() => {}} />);

  const title = await screen.findByLabelText("Title");
  expect(screen.getByRole("button", { name: "Save as v3" })).toBeDisabled();
  await userEvent.clear(title);
  await userEvent.type(title, "Edited");
  await userEvent.click(screen.getByRole("button", { name: "Save as v3" }));

  await waitFor(() => expect(sentBody(fetchMock, "POST", "/projects/1/storyboards")).toBeDefined());
  const body = sentBody(fetchMock, "POST", "/projects/1/storyboards");
  expect(body.base_version).toBe(2);
  expect(body.content.title).toBe("Edited");
  expect(body.content.scenes.map((s: { scene_id: string }) => s.scene_id)).toEqual(["a", "b"]);
});

it("reorders scenes before saving", async () => {
  const fetchMock = api([["POST", "/projects/1/storyboards", board(3, "x"), 201]]);
  renderWithQuery(<StoryboardPanel projectId={1} onNeedConcept={() => {}} />);

  await userEvent.click(await screen.findByRole("button", { name: "Move scene 1 down" }));
  await userEvent.click(screen.getByRole("button", { name: "Save as v3" }));

  await waitFor(() => expect(sentBody(fetchMock, "POST", "/projects/1/storyboards")).toBeDefined());
  const ids = sentBody(fetchMock, "POST", "/projects/1/storyboards").content.scenes.map(
    (s: { scene_id: string }) => s.scene_id,
  );
  expect(ids).toEqual(["b", "a"]);
});

it("opens older versions read-only and restores them as a new version", async () => {
  const fetchMock = api([["POST", "/projects/1/storyboards/1/restore", board(3, "First board"), 201]]);
  renderWithQuery(<StoryboardPanel projectId={1} onNeedConcept={() => {}} />);

  const rail = await screen.findByRole("navigation", { name: "Storyboard versions" });
  await userEvent.click(within(rail).getByRole("button", { name: /^v1\b/ }));

  expect(await screen.findByRole("heading", { name: "First board" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Save as/ })).not.toBeInTheDocument();
  expect(screen.getByText("Approved checkpoint")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Restore this version" }));

  await waitFor(() =>
    expect(
      fetchMock.mock.calls.some(([u, i]) => String(u).endsWith("/storyboards/1/restore") && i?.method === "POST"),
    ).toBe(true),
  );
});

it("approves the selected version", async () => {
  const fetchMock = api([["POST", "/projects/1/storyboards/2/approve", meta(2, { approved: true })]]);
  renderWithQuery(<StoryboardPanel projectId={1} onNeedConcept={() => {}} />);

  await userEvent.click(await screen.findByRole("button", { name: "Approve v2" }));

  await waitFor(() =>
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/storyboards/2/approve"))).toBe(true),
  );
});

it("sends a refine request scoped to the ticked scenes", async () => {
  const fetchMock = api([
    ["POST", "/projects/1/storyboards/2/refine", { id: 9, kind: "refine", status: "queued" }, 202],
  ]);
  renderWithQuery(<StoryboardPanel projectId={1} onNeedConcept={() => {}} />);

  const second = await screen.findByRole("listitem", { name: "Scene 2" });
  await userEvent.click(within(second).getByLabelText("Refine target"));
  await userEvent.type(screen.getByLabelText("Refine with AI"), "Punchier ending");
  await userEvent.click(screen.getByRole("button", { name: "Refine 1 selected scene" }));

  await waitFor(() =>
    expect(sentBody(fetchMock, "POST", "/projects/1/storyboards/2/refine")).toEqual({
      instructions: "Punchier ending",
      scene_ids: ["b"],
    }),
  );
});

it("blocks refining while there are unsaved edits", async () => {
  api();
  renderWithQuery(<StoryboardPanel projectId={1} onNeedConcept={() => {}} />);

  await userEvent.type(await screen.findByLabelText("Refine with AI"), "x");
  expect(screen.getByRole("button", { name: /Refine whole storyboard/ })).toBeEnabled();
  await userEvent.type(screen.getByLabelText("Title"), "!");

  expect(screen.getByRole("button", { name: /Refine whole storyboard/ })).toBeDisabled();
});
