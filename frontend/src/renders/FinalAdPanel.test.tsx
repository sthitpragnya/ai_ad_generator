import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { RenderPlan, RenderSceneRow, RenderVersion } from "../api/types";
import { mockApi, renderWithQuery, sentBody } from "../studio/testing";
import { FinalAdPanel } from "./FinalAdPanel";

const S1 = "11111111-1111-4111-8111-111111111111";
const S2 = "22222222-2222-4222-8222-222222222222";

function row(id: string, index: number, over: Partial<RenderSceneRow> = {}): RenderSceneRow {
  return {
    index, scene_id: id, cut: 1.5, vo_line: "", title: "", generation_mode: "image_to_video",
    ready: true, problem: "", asset_id: 5, clip_seconds: 5, clip_version: 1, ...over,
  };
}

function plan(over: Partial<RenderPlan> = {}): RenderPlan {
  return {
    storyboard_version: 2,
    scenes: [row(S1, 0, { vo_line: "Grab a Coke" }), row(S2, 1)],
    ready: true,
    settings: {
      voice: "coral", voice_instructions: "Upbeat", voice_style: "", default_transition: "cut",
      transition_seconds: 0.3, transition_overrides: {}, captions: true, titles: true,
      end_card: true, end_card_cta: "Grab a Coke", end_card_seconds: 1.5, logo_watermark: false,
      music_asset_id: null, music_volume_db: -18,
    },
    timeline: {
      clips: [], transitions: [], end_card: { start: 3, seconds: 1.5 },
      voice: [{ scene_id: S1, text: "Grab a Coke", start: 0, seconds: 0.8, speed: 1 }],
      cues: [], hold_seconds: 0, total_seconds: 4.5, warnings: [],
    },
    tts: { uncached_characters: 11, estimate_usd: 0.0002 },
    options: {
      tts_backend: "openai",
      voices: [
        { id: "coral", label: "Coral", styles: [] },
        { id: "onyx", label: "Onyx", styles: [] },
      ],
      transitions: ["cut", "crossfade", "dip_black"],
    },
    ...over,
  };
}

const version = (v: number, final = false): RenderVersion => ({
  id: v, version: v, asset_id: 30 + v, duration_seconds: 4.5, final,
  warnings: v === 2 ? ["Voiceover sped up to 1.1× to fit the ad."] : [],
  storyboard_version: 2, created_at: "2026-11-03T10:00:00Z",
});

function api(p: RenderPlan | null, extra: Parameters<typeof mockApi>[0] = [], versions: RenderVersion[] = []) {
  return mockApi([
    ...extra,
    p ? ["GET", "/projects/1/renders/plan", p] : ["GET", "/projects/1/renders/plan", { detail: "x" }, 409],
    ["GET", "/projects/1/renders", versions],
    ["GET", "/projects/1/jobs", []],
    ["GET", "/projects/1/assets", { items: [{ id: 9, kind: "audio", origin: "upload", original_filename: "beat.mp3", content_type: "audio/mpeg", size_bytes: 1, status: "ready", version: 1, created_at: "" }], count: 1 }],
    ["GET", "/projects/1/assets/31/download", { url: "http://blob/1.mp4" }],
    ["GET", "/projects/1/assets/32/download", { url: "http://blob/2.mp4" }],
  ]);
}

it("asks for an approved storyboard first", async () => {
  api(null);
  const onNeed = vi.fn();
  renderWithQuery(<FinalAdPanel projectId={1} onNeedStoryboard={onNeed} onNeedScenes={vi.fn()} />);
  await userEvent.click(await screen.findByRole("button", { name: /go to storyboard/i }));
  expect(onNeed).toHaveBeenCalled();
});

it("lists scenes that are not ready and blocks rendering", async () => {
  api(plan({ ready: false, scenes: [row(S1, 0), row(S2, 1, { ready: false, problem: "no approved clip yet" })] }));
  renderWithQuery(<FinalAdPanel projectId={1} onNeedStoryboard={vi.fn()} onNeedScenes={vi.fn()} />);
  expect(await screen.findByText(/scene 2: no approved clip yet/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^render/i })).toBeDisabled();
});

it("saves per-boundary transition overrides and music, then renders", async () => {
  const fetchMock = api(plan(), [
    ["PUT", "/projects/1/render-settings", {}],
    ["POST", "/projects/1/renders", { id: 50, kind: "render", status: "queued" }, 202],
  ]);
  renderWithQuery(<FinalAdPanel projectId={1} onNeedStoryboard={vi.fn()} onNeedScenes={vi.fn()} />);

  await userEvent.selectOptions(await screen.findByLabelText(/scene 1 → 2/i), "dip_black");
  await userEvent.selectOptions(screen.getByLabelText(/music/i), "9");
  await userEvent.click(screen.getByRole("button", { name: /^render/i }));

  await waitFor(() => expect(sentBody(fetchMock, "POST", "/projects/1/renders")).toBeDefined());
  const saved = sentBody(fetchMock, "PUT", "/projects/1/render-settings");
  expect(saved.transition_overrides).toEqual({ [S1]: "dip_black" });
  expect(saved.music_asset_id).toBe(9);
  expect(saved.voice).toBe("coral");
});

it("choosing the default for a boundary removes its override", async () => {
  const p = plan();
  p.settings.transition_overrides = { [S1]: "crossfade" };
  const fetchMock = api(p, [["PUT", "/projects/1/render-settings", {}]]);
  renderWithQuery(<FinalAdPanel projectId={1} onNeedStoryboard={vi.fn()} onNeedScenes={vi.fn()} />);

  await userEvent.selectOptions(await screen.findByLabelText(/scene 1 → 2/i), "");
  await userEvent.click(screen.getByRole("button", { name: /save settings/i }));

  await waitFor(() =>
    expect(sentBody(fetchMock, "PUT", "/projects/1/render-settings").transition_overrides).toEqual({}),
  );
});

it("shows the estimated voice cost and timeline warnings", async () => {
  const p = plan();
  p.timeline.warnings = ["Voiceover runs 0.8s past the end even at 1.15×; the last frame is held."];
  api(p);
  renderWithQuery(<FinalAdPanel projectId={1} onNeedStoryboard={vi.fn()} onNeedScenes={vi.fn()} />);
  expect(await screen.findByText(/past the end/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^render/i })).toHaveTextContent(/voice ≈ \$0\.00/i);
});

it("lists render versions with warnings and marks one final", async () => {
  const fetchMock = api(plan(), [["POST", "/projects/1/renders/2/final", version(2, true)]], [version(2), version(1, true)]);
  renderWithQuery(<FinalAdPanel projectId={1} onNeedStoryboard={vi.fn()} onNeedScenes={vi.fn()} />);

  expect(await screen.findByText(/sped up to 1\.1×/i)).toBeInTheDocument();
  expect(screen.getByText(/final ✓/i)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: /mark v2 final/i }));
  await waitFor(() => expect(sentBody(fetchMock, "POST", "/projects/1/renders/2/final")).toBeDefined());
});

it("offers MAI voice styles and sends the chosen voice and style", async () => {
  const p = plan();
  p.settings.voice = "en-US-Ethan";
  p.options = {
    tts_backend: "speech",
    voices: [
      { id: "en-US-Ethan", label: "Ethan · English (United States) · Male", styles: ["excited", "happy"] },
      { id: "hi-IN-Kavya", label: "Kavya · Hindi (India) · Female", styles: [] },
    ],
    transitions: ["cut"],
  };
  const fetchMock = api(p, [["PUT", "/projects/1/render-settings", {}]]);
  renderWithQuery(<FinalAdPanel projectId={1} onNeedStoryboard={vi.fn()} onNeedScenes={vi.fn()} />);

  await userEvent.selectOptions(await screen.findByLabelText(/^style/i), "excited");
  expect(screen.queryByLabelText(/delivery style/i)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: /save settings/i }));
  await waitFor(() => expect(sentBody(fetchMock, "PUT", "/projects/1/render-settings")?.voice_style).toBe("excited"));

  await userEvent.selectOptions(screen.getByRole("combobox", { name: /^voice$/i }), "hi-IN-Kavya");
  expect(screen.queryByLabelText(/^style/i)).not.toBeInTheDocument();
});
