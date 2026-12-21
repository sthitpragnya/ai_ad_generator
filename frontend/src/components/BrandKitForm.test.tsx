import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { BrandKitForm } from "./BrandKitForm";

const kit = {
  product_url: null,
  colors: ["#E8572A"],
  claims: [],
  tone_notes: "",
  logo_asset_id: null,
  updated_at: "2026-11-02T00:00:00Z",
};

function mockApi() {
  document.cookie = "csrftoken=t; path=/";
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.endsWith("/brand-kit") && init?.method === "PUT") {
      return new Response(JSON.stringify({ ...kit, ...JSON.parse(String(init.body)) }), {
        status: 200,
      });
    }
    if (url.endsWith("/brand-kit")) return new Response(JSON.stringify(kit), { status: 200 });
    if (url.includes("/assets")) return new Response(JSON.stringify({ items: [], count: 0 }));
    return new Response(null, { status: 404 });
  });
}

function renderForm() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <BrandKitForm projectId={1} />
    </QueryClientProvider>,
  );
}

describe("BrandKitForm colour hex input", () => {
  it("lets the hex code be typed and keeps the colour picker in sync", async () => {
    mockApi();
    renderForm();
    const hex = await screen.findByLabelText("Colour 1 hex code");

    await userEvent.clear(hex);
    await userEvent.type(hex, "#12ab34");

    expect(hex).toHaveValue("#12ab34");
    expect(screen.getByLabelText("Colour 1")).toHaveValue("#12ab34");
  });

  it("accepts a code typed without the leading # and saves it normalised", async () => {
    const fetchMock = mockApi();
    renderForm();
    const hex = await screen.findByLabelText("Colour 1 hex code");

    await userEvent.clear(hex);
    await userEvent.type(hex, "00ff00");
    await userEvent.click(screen.getByRole("button", { name: "Save brand kit" }));

    await waitFor(() => expect(screen.getByText("Saved")).toBeInTheDocument());
    const put = fetchMock.mock.calls.find(([, init]) => init?.method === "PUT")!;
    expect(JSON.parse(String(put[1]?.body)).colors).toEqual(["#00FF00"]);
  });

  it("flags an invalid code and blocks saving until it is fixed", async () => {
    const fetchMock = mockApi();
    renderForm();
    const hex = await screen.findByLabelText("Colour 1 hex code");

    await userEvent.clear(hex);
    await userEvent.type(hex, "#12zz");

    expect(hex).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Save brand kit" })).toBeDisabled();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
  });

  it("updates the hex code when a colour is picked", async () => {
    mockApi();
    renderForm();
    const picker = await screen.findByLabelText("Colour 1");

    // Native colour pickers can't be driven by typing; fire the change the browser would.
    const { fireEvent } = await import("@testing-library/react");
    fireEvent.input(picker, { target: { value: "#336699" } });

    expect(screen.getByLabelText("Colour 1 hex code")).toHaveValue("#336699");
  });
});

describe("BrandKitForm product references", () => {
  it("lets up to four uploaded images be chosen and saves them", async () => {
    document.cookie = "csrftoken=t; path=/";
    const images = [1, 2, 3, 4, 5].map((id) => ({
      id, kind: "image", origin: "upload", original_filename: `p${id}.png`,
      content_type: "image/png", size_bytes: 1, status: "ready", version: 1, created_at: "",
    }));
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/brand-kit") && init?.method === "PUT") {
        return new Response(JSON.stringify({ ...kit, ...JSON.parse(String(init.body)) }));
      }
      if (url.endsWith("/brand-kit")) {
        return new Response(JSON.stringify({ ...kit, reference_asset_ids: [], logo_as_reference: false }));
      }
      if (url.includes("/download")) return new Response(JSON.stringify({ url: "http://blob/x" }));
      if (url.includes("/assets")) return new Response(JSON.stringify({ items: images, count: 5 }));
      return new Response(null, { status: 404 });
    });
    renderForm();

    for (const id of [1, 2, 3, 4]) {
      await userEvent.click(await screen.findByLabelText(`Use p${id}.png as a product reference`));
    }
    expect(screen.getByLabelText("Use p5.png as a product reference")).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Save brand kit" }));

    await waitFor(() => expect(screen.getByText("Saved")).toBeInTheDocument());
    const put = fetchMock.mock.calls.find(([, init]) => init?.method === "PUT")!;
    expect(JSON.parse(String(put[1]?.body)).reference_asset_ids).toEqual([1, 2, 3, 4]);
  });
});
