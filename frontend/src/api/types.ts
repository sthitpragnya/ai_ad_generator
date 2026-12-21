// Hand-written mirrors of the API schemas. `make gen-api-types` emits src/api/schema.d.ts from
// the live OpenAPI document for cross-checking as the API grows.

export interface Me {
  id: number;
  email: string;
}

export interface Project {
  id: number;
  name: string;
  client_name: string;
  description: string;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface Page<T> {
  items: T[];
  count: number;
}

export interface BrandKit {
  product_url: string | null;
  colors: string[];
  claims: string[];
  tone_notes: string;
  logo_asset_id: number | null;
  reference_asset_ids: number[];
  logo_as_reference: boolean;
  updated_at: string;
}

export type BrandKitInput = Omit<BrandKit, "updated_at">;

export type AssetKind = "image" | "logo" | "video" | "audio";
export type AssetStatus = "pending" | "ready" | "failed";

export interface Asset {
  id: number;
  kind: AssetKind;
  origin: "upload" | "generated";
  original_filename: string;
  content_type: string;
  size_bytes: number;
  status: AssetStatus;
  version: number;
  created_at: string;
}

// --- studio (M2) -------------------------------------------------------------------------------

export interface BriefInput {
  objective: string;
  audience: string;
  platform: string;
  duration_seconds: number;
  key_message: string;
  cta: string;
  mandatory_points: string[];
  notes: string;
}

export interface Brief extends BriefInput {
  updated_at: string;
}

export type JobKind =
  | "concepts"
  | "storyboard"
  | "refine"
  | "keyframe"
  | "keyframe_refine"
  | "video"
  | "still"
  | "render";

export type StillMotion = "push_in" | "pull_out" | "pan_left" | "pan_right";
export type JobStatus = "queued" | "running" | "succeeded" | "failed";

export interface Job {
  id: number;
  kind: JobKind;
  scene_id: string | null;
  status: JobStatus;
  phase: string;
  error_code: string;
  error_message: string;
  usage: { prompt_tokens?: number; completion_tokens?: number; images?: number; characters?: number };
  cost_usd: number | null;
  storyboard_version: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Concept {
  id: number;
  job_id: number;
  index: number;
  title: string;
  hook: string;
  angle: string;
  emotion: string;
  cta: string;
  rationale: string;
  created_at: string;
}

export type GenerationMode = "image_to_video" | "text_to_video" | "still" | "uploaded_footage";

export interface Scene {
  scene_id: string;
  duration_seconds: number;
  shot_prompt: string;
  camera: string;
  vo_line: string;
  on_screen_text: string;
  generation_mode: GenerationMode;
  asset_id: number | null;
}

export interface StoryboardContent {
  title: string;
  scenes: Scene[];
}

export type StoryboardSource = "generated" | "edited" | "refined" | "restored";

export interface StoryboardMeta {
  id: number;
  version: number;
  source: StoryboardSource;
  parent_version: number | null;
  concept_id: number | null;
  concept_title: string | null;
  note: string;
  approved: boolean;
  approved_at: string | null;
  scene_count: number;
  total_seconds: number;
  created_at: string;
}

export interface Storyboard extends StoryboardMeta {
  content: StoryboardContent;
  duration_warning: string | null;
}

// --- scenes (M3) -------------------------------------------------------------------------------

export interface QCReport {
  passes?: boolean | null;
  score?: number | null;
  summary?: string;
  issues?: { type: string; detail: string }[];
  flagged?: boolean;
  attempt?: number;
  checked?: boolean;
}

export interface Keyframe {
  id: number;
  version: number;
  source: "generated" | "refined" | "uploaded" | "restored";
  parent_version: number | null;
  asset_id: number;
  prompt: string;
  qc: QCReport;
  approved: boolean;
  outdated: boolean;
  created_at: string;
}

export type Resolution = "480p" | "768p";

export interface Clip {
  id: number;
  version: number;
  keyframe_version: number | null;
  asset_id: number;
  duration_seconds: number;
  cut_seconds: number | null;
  resolution: Resolution | "still";
  cost_usd: number | null;
  qc: QCReport;
  approved: boolean;
  created_at: string;
}

export interface SceneRow {
  index: number;
  scene: Scene;
  needs_keyframe: boolean;
  video_problem: string | null;
  generate_seconds: number | null;
  keyframe: Keyframe | null;
  keyframe_count: number;
  clip: Clip | null;
  clip_count: number;
  active_job: Job | null;
}

export interface SceneBoard {
  storyboard_version: number;
  budget: { video_seconds_cap: number; used_today: number; remaining: number };
  prices: { image_usd: number; video_per_second_usd: Record<Resolution, number> };
  scenes: SceneRow[];
}

// --- final ad (M4) -----------------------------------------------------------------------------

export type Transition =
  | "cut" | "crossfade" | "dip_black" | "dip_white" | "slide" | "wipe" | "zoom" | "smooth";

export interface RenderSettings {
  voice: string;
  voice_instructions: string;
  voice_style: string;
  default_transition: Transition;
  transition_seconds: number;
  transition_overrides: Record<string, Transition>;
  captions: boolean;
  titles: boolean;
  end_card: boolean;
  end_card_cta: string;
  end_card_seconds: number;
  logo_watermark: boolean;
  music_asset_id: number | null;
  music_volume_db: number;
}

export interface VoiceOption {
  id: string;
  label: string;
  styles: string[];
}

export interface RenderSceneRow {
  index: number;
  scene_id: string;
  cut: number;
  vo_line: string;
  title: string;
  generation_mode: GenerationMode;
  ready: boolean;
  problem: string;
  asset_id: number | null;
  clip_seconds: number | null;
  clip_version: number | null;
}

export interface Timeline {
  clips: { scene_id: string; start: number; in_point: number; out_point: number; hold: number }[];
  transitions: { kind: string; at: number; seconds: number }[];
  end_card: { start: number; seconds: number } | null;
  voice: { scene_id: string; text: string; start: number; seconds: number; speed: number }[];
  cues: { start: number; end: number; text: string; style: "caption" | "title" }[];
  hold_seconds: number;
  total_seconds: number;
  warnings: string[];
}

export interface RenderPlan {
  storyboard_version: number;
  scenes: RenderSceneRow[];
  ready: boolean;
  settings: RenderSettings;
  timeline: Timeline;
  tts: { uncached_characters: number; estimate_usd: number };
  options: {
    tts_backend: "fake" | "openai" | "speech";
    voices: VoiceOption[];
    transitions: Transition[];
  };
}

export interface RenderVersion {
  id: number;
  version: number;
  asset_id: number;
  duration_seconds: number;
  final: boolean;
  warnings: string[];
  storyboard_version: number | null;
  created_at: string;
}
