import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { SceneBoard, SceneRow } from "../api/types";
import { mockApi, renderWithQuery, sentBody } from "../studio/testing";
import { ScenesPanel } from "./ScenesPanel";

const S1 = "11111111-1111-4111-8111-111111111111";
const S2 = "22222222-2222-4222-8222-222222222222";

function row(over: Partial<SceneRow> & { id: string; seconds?: number; mode?: SceneRow["scene"]["generation_mode"] }): SceneRow {
  const { id, seconds = 5, mode = "image_to_video", ...rest } = over;
  return {
    index: 0,
    scene: {
      scene_id: id, duration_seconds: seconds, shot_prompt: "Cola on a towel", camera: "",
      vo_line: "", on_screen_text: "", generation_mode: mode, asset_id: null,
    },
    needs_keyframe: mode === "image_to_video" || mode === "still",
    video_problem: null,
    generate_seconds:
      mode === "uploaded_footage" ? null : mode === "still" ? seconds + 0.5 : Math.max(5, Math.ceil(seconds + 0.5)),
    keyframe: null,
    keyframe_count: 0,
    clip: null,
    clip_count: 0,
    active_job: null,
    ...rest,
  };
}

const keyframe = (approved: boolean) => ({
  id: 1, version: 1, source: "generated" as const, parent_version: null, asset_id: 7,
  prompt: "p", approved, outdated: false, created_at: "2026-11-03T10:00:00Z",
  qc: { checked: true, passes: true, score: 9, summary: "ok", issues: [] },
});

function board(scenes: SceneRow[], remaining = 60): SceneBoard {
  return {
    storyboard_version: 3,
    budget: { video_seconds_cap: 60, used_today: 60 - remaining, remaining },
    prices: { image_usd: 0.04, video_per_second_usd: { "480p": 0.05, "768p": 0.1 } },
    scenes: scenes.map((s, i) => ({ ...s, index: i })),
  };
}

function api(b: SceneBoard | null, extra: Parameters<typeof mockApi>[0] = []) {
  return mockApi([
    ...extra,
    b ? ["GET", "/projects/1/scenes", b] : ["GET", "/projects/1/scenes", { detail: "approve" }, 409],
    ["GET", "/projects/1/assets", { items: [], count: 0 }],
    ["GET", "/projects/1/assets/7/download", { url: "http://blob/x.png" }],
  ]);
}

it("asks for an approved storyboard first", async () => {
  api(null);
  const onNeed = vi.fn();
  renderWithQuery(<ScenesPanel projectId={1} onNeedStoryboard={onNeed} />);

  await userEvent.click(await screen.findByRole("button", { name: "Go to storyboard" }));
  expect(onNeed).toHaveBeenCalled();
});

it("shows the video budget and blocks video until the keyframe is approved", async () => {
  api(board([row({ id: S1, keyframe: keyframe(false), keyframe_count: 1 })], 45));
  renderWithQuery(<ScenesPanel projectId={1} onNeedStoryboard={() => {}} />);

  expect(await screen.findByLabelText("Video budget today")).toHaveTextContent("15/60s");
  const scene = screen.getByRole("listitem", { name: "Scene 1" });
  expect(within(scene).getByRole("button", { name: /Generate 6s \(uses 5s\) draft · ~\$0.30/ })).toBeDisabled();
  expect(within(scene).getByText("Approve a keyframe first.")).toBeInTheDocument();
  expect(within(scene).getByRole("button", { name: "Approve v1" })).toBeEnabled();
});

it("generates a final-quality clip with the matching estimate", async () => {
  const fetchMock = api(board([row({ id: S1, keyframe: keyframe(true), keyframe_count: 1 })]), [
    ["POST", `/projects/1/scenes/${S1}/clips/generate`, { id: 9, kind: "video", status: "queued" }, 202],
  ]);
  renderWithQuery(<ScenesPanel projectId={1} onNeedStoryboard={() => {}} />);

  await userEvent.click(await screen.findByRole("radio", { name: "Final 768p" }));
  await userEvent.click(screen.getByRole("button", { name: /Generate 6s \(uses 5s\) final · ~\$0.60/ }));

  await waitFor(() =>
    expect(sentBody(fetchMock, "POST", `/scenes/${S1}/clips/generate`)).toEqual({ resolution: "768p" }),
  );
});

it("flags scenes the video model cannot render and respects the daily limit", async () => {
  api(
    board(
      [
        row({ id: S1, seconds: 16, video_problem: "Cuts must be 1–15s in half-second steps (this one is 16s)." }),
        row({ id: S2, seconds: 8, mode: "text_to_video" }),
      ],
      5,
    ),
  );
  renderWithQuery(<ScenesPanel projectId={1} onNeedStoryboard={() => {}} />);

  const first = await screen.findByRole("listitem", { name: "Scene 1" });
  expect(within(first).getByText(/Cuts must be 1–15s/)).toBeInTheDocument();
  const second = screen.getByRole("listitem", { name: "Scene 2" });
  expect(within(second).getByText(/No keyframe/)).toBeInTheDocument();
  expect(within(second).getByRole("button", { name: /Generate 9s \(uses 8s\) draft/ })).toBeDisabled();
  expect(within(second).getByText("Daily video limit: 5s left today.")).toBeInTheDocument();
});

it("generates a keyframe with its estimate and disables the card while a job runs", async () => {
  const fetchMock = api(
    board([
      row({ id: S1 }),
      row({ id: S2, active_job: { id: 5, kind: "keyframe", scene_id: S2, status: "running", phase: "checking", error_code: "", error_message: "", usage: {}, cost_usd: null, storyboard_version: null, created_at: "", started_at: null, finished_at: null } }),
    ]),
    [["POST", `/projects/1/scenes/${S1}/keyframes/generate`, { id: 6, kind: "keyframe", status: "queued" }, 202]],
  );
  renderWithQuery(<ScenesPanel projectId={1} onNeedStoryboard={() => {}} />);

  const busy = await screen.findByRole("listitem", { name: "Scene 2" });
  expect(within(busy).getByRole("status")).toHaveTextContent("Checking quality…");
  expect(within(busy).getByRole("button", { name: /Generate · ~\$0.04/ })).toBeDisabled();

  const idle = screen.getByRole("listitem", { name: "Scene 1" });
  await userEvent.click(within(idle).getByRole("button", { name: /Generate · ~\$0.04/ }));
  await waitFor(() =>
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith(`/scenes/${S1}/keyframes/generate`))).toBe(true),
  );
});

it("shows QC issues on a flagged keyframe", async () => {
  const flagged = { ...keyframe(false), qc: { checked: true, passes: false, flagged: true, score: 3, summary: "Warped label", issues: [{ type: "artifact", detail: "Label melts" }] } };
  api(board([row({ id: S1, keyframe: flagged, keyframe_count: 3 })]));
  renderWithQuery(<ScenesPanel projectId={1} onNeedStoryboard={() => {}} />);

  expect(await screen.findByText(/Flagged by QC · 3\/10/)).toBeInTheDocument();
  expect(screen.getByText("Label melts")).toBeInTheDocument();
});

it("explains that a short cut generates the model's minimum and is trimmed", async () => {
  api(board([row({ id: S1, seconds: 2, keyframe: keyframe(true), keyframe_count: 1 })]));
  renderWithQuery(<ScenesPanel projectId={1} onNeedStoryboard={() => {}} />);

  expect(await screen.findByRole("button", { name: /Generate 5s \(uses 2s\) draft · ~\$0.25/ })).toBeEnabled();
});

it("renders a still scene from its keyframe with the chosen camera move", async () => {
  const fetchMock = api(board([row({ id: S1, seconds: 2, mode: "still", keyframe: keyframe(true), keyframe_count: 1 })]), [
    ["POST", `/projects/1/scenes/${S1}/clips/still`, { id: 3, kind: "still", status: "queued" }, 202],
  ]);
  renderWithQuery(<ScenesPanel projectId={1} onNeedStoryboard={() => {}} />);

  const scene = await screen.findByRole("listitem", { name: "Scene 1" });
  expect(within(scene).queryByRole("button", { name: /Generate .* draft/ })).not.toBeInTheDocument();
  await userEvent.selectOptions(within(scene).getByLabelText("Camera move"), "pan_left");
  await userEvent.click(within(scene).getByRole("button", { name: "Render 2s still · free" }));

  await waitFor(() =>
    expect(sentBody(fetchMock, "POST", `/scenes/${S1}/clips/still`)).toEqual({ motion: "pan_left" }),
  );
});
