"""Workflow names and task queues shared by the API (which starts workflows) and the workers.

Versioning: pipeline steps will change while projects are in flight for days. Gate every
behaviour change inside a workflow with `workflow.patched("<change-id>")` (keep old branch until
no running workflow can hit it), and record patch ids here so they are never reused.
"""

# Task queues — one per modality so each gets its own concurrency and rate limits (M2+).
TASK_QUEUE_SYSTEM = "system"
TASK_QUEUE_LLM = "llm"
TASK_QUEUE_IMAGE = "image"
TASK_QUEUE_VIDEO = "video"
TASK_QUEUE_TTS = "tts"
TASK_QUEUE_RENDER = "render"

# Workflow / activity names
HEALTH_CHECK_WORKFLOW = "HealthCheckWorkflow"
PING_DB_ACTIVITY = "ping_db"

# Studio (M2): one short workflow per GenerationJob, workflow id "studio-job-<job id>".
STUDIO_JOB_WORKFLOW = "StudioJobWorkflow"
STUDIO_MARK_RUNNING_ACTIVITY = "studio_mark_running"
STUDIO_RESERVE_BUDGET_ACTIVITY = "reserve_budget"  # credits seam (M5): no-op for now
STUDIO_GENERATE_ACTIVITY = "studio_generate"
STUDIO_PERSIST_ACTIVITY = "studio_persist"
STUDIO_SETTLE_USAGE_ACTIVITY = "settle_usage"  # credits seam (M5): records usage + emits event
STUDIO_MARK_FINISHED_ACTIVITY = "studio_mark_finished"


# Scenes (M3): KeyframeWorkflow on the image queue, VideoWorkflow on the video queue.
KEYFRAME_WORKFLOW = "KeyframeWorkflow"
VIDEO_WORKFLOW = "VideoWorkflow"
STILL_WORKFLOW = "StillWorkflow"
STILL_RENDER_ACTIVITY = "still_render"
JOB_PHASE_ACTIVITY = "job_phase"
KEYFRAME_GENERATE_ACTIVITY = "keyframe_generate"
KEYFRAME_QC_ACTIVITY = "keyframe_qc"
VIDEO_SUBMIT_ACTIVITY = "video_submit"
VIDEO_STATUS_ACTIVITY = "video_status"
VIDEO_STORE_ACTIVITY = "video_store"
VIDEO_QC_ACTIVITY = "video_qc"

# Final ad (M4): RenderWorkflow on the render queue; voice lines are synthesized on the tts queue.
RENDER_WORKFLOW = "RenderWorkflow"
RENDER_PREPARE_ACTIVITY = "render_prepare"
TTS_LINE_ACTIVITY = "tts_line"
RENDER_ASSEMBLE_ACTIVITY = "render_assemble"

# GenerationJob.kind → (workflow, task queue)
JOB_WORKFLOWS = {
    "concepts": (STUDIO_JOB_WORKFLOW, TASK_QUEUE_LLM),
    "storyboard": (STUDIO_JOB_WORKFLOW, TASK_QUEUE_LLM),
    "refine": (STUDIO_JOB_WORKFLOW, TASK_QUEUE_LLM),
    "keyframe": (KEYFRAME_WORKFLOW, TASK_QUEUE_IMAGE),
    "keyframe_refine": (KEYFRAME_WORKFLOW, TASK_QUEUE_IMAGE),
    "video": (VIDEO_WORKFLOW, TASK_QUEUE_VIDEO),
    "still": (STILL_WORKFLOW, TASK_QUEUE_RENDER),
    "render": (RENDER_WORKFLOW, TASK_QUEUE_RENDER),
}


def studio_workflow_id(job_id: int) -> str:
    return f"studio-job-{job_id}"


# Patch ids in use (append-only).
PATCH_IDS: tuple[str, ...] = ()
