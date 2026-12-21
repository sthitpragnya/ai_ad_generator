import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ConceptsPanel } from "./ConceptsPanel";
import { mockApi, renderWithQuery, sentBody } from "./testing";

const concept = {
  id: 5, job_id: 2, index: 0, title: "Beach day", hook: "Splash", angle: "Fun in the sun",
  emotion: "Joy", cta: "Buy", rationale: "Summer", created_at: "2026-11-03T10:00:00Z",
};
const brief = ["GET", "/projects/1/brief", { objective: "x", duration_seconds: 30 }] as const;

it("asks for a brief before concepts can be generated", async () => {
  mockApi([
    ["GET", "/projects/1/brief", { detail: "none" }, 404],
    ["GET", "/projects/1/concepts", []],
    ["GET", "/projects/1/jobs", []],
  ]);
  const onNeedBrief = vi.fn();
  renderWithQuery(<ConceptsPanel projectId={1} onNeedBrief={onNeedBrief} />);

  await userEvent.click(await screen.findByRole("button", { name: "Write the brief" }));
  expect(onNeedBrief).toHaveBeenCalled();
});

it("disables generation while a job is running", async () => {
  mockApi([
    [...brief],
    ["GET", "/projects/1/concepts", [concept]],
    ["GET", "/projects/1/jobs", [{ id: 3, kind: "concepts", status: "running" }]],
  ]);
  renderWithQuery(<ConceptsPanel projectId={1} onNeedBrief={() => {}} />);

  expect(await screen.findByText("Beach day")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Generate more concepts" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Build storyboard from Beach day" })).toBeDisabled();
});

it("builds a storyboard from the chosen concept", async () => {
  const fetchMock = mockApi([
    [...brief],
    ["GET", "/projects/1/concepts", [concept]],
    ["GET", "/projects/1/jobs", []],
    ["POST", "/projects/1/concepts/5/storyboard", { id: 4, kind: "storyboard", status: "queued" }, 202],
  ]);
  renderWithQuery(<ConceptsPanel projectId={1} onNeedBrief={() => {}} />);

  await userEvent.click(await screen.findByRole("button", { name: "Build storyboard from Beach day" }));

  await vi.waitFor(() =>
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/concepts/5/storyboard"))).toBe(true),
  );
  expect(sentBody(fetchMock, "POST", "/concepts/5/storyboard")).toBeNull();
});
