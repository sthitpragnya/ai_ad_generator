import { uploadAsset } from "./uploadAsset";

type Listener = (e: { loaded: number; total: number; lengthComputable: boolean }) => void;

/** Minimal XMLHttpRequest stand-in: the browser API is the boundary we can't run in jsdom. */
class FakeXhr {
  static last: FakeXhr;
  static respondWith = 201;
  method = "";
  url = "";
  headers: Record<string, string> = {};
  body: unknown;
  status = 0;
  upload: { onprogress: Listener | null } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;

  constructor() {
    FakeXhr.last = this;
  }
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }
  send(body: unknown) {
    this.body = body;
    this.upload.onprogress?.({ loaded: 5, total: 10, lengthComputable: true });
    this.upload.onprogress?.({ loaded: 10, total: 10, lengthComputable: true });
    this.status = FakeXhr.respondWith;
    this.onload?.();
  }
}

const asset = { id: 7, kind: "image", status: "pending", original_filename: "a.png" };

function mockApi(completeStatus = 200) {
  document.cookie = "csrftoken=t; path=/";
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.endsWith("/assets/uploads")) {
      return new Response(
        JSON.stringify({ asset, upload_url: "https://blob.test/c/k?sig=x" }),
        { status: 201 },
      );
    }
    if (url.endsWith("/assets/7/complete") && init?.method === "POST") {
      return new Response(JSON.stringify({ ...asset, status: "ready" }), { status: completeStatus });
    }
    return new Response(null, { status: 404 });
  });
}

describe("uploadAsset", () => {
  beforeEach(() => {
    FakeXhr.respondWith = 201;
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("starts the upload, PUTs the file to the SAS URL with progress, then completes it", async () => {
    const fetchMock = mockApi();
    const file = new File([new Uint8Array(10)], "a.png", { type: "image/png" });
    const progress: number[] = [];

    const result = await uploadAsset(3, file, { kind: "logo", onProgress: (p) => progress.push(p) });

    const startBody = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
    expect(startBody).toEqual({ filename: "a.png", content_type: "image/png", size: 10, kind: "logo" });
    expect(FakeXhr.last.method).toBe("PUT");
    expect(FakeXhr.last.url).toBe("https://blob.test/c/k?sig=x");
    expect(FakeXhr.last.headers).toMatchObject({
      "x-ms-blob-type": "BlockBlob",
      "Content-Type": "image/png",
    });
    expect(FakeXhr.last.body).toBe(file);
    expect(progress).toEqual([0.5, 1]);
    expect(String(fetchMock.mock.calls[1][0])).toBe("/api/v1/projects/3/assets/7/complete");
    expect(result.status).toBe("ready");
  });

  it("rejects without completing when the storage PUT fails", async () => {
    const fetchMock = mockApi();
    FakeXhr.respondWith = 403;
    const file = new File([new Uint8Array(4)], "a.png", { type: "image/png" });

    await expect(uploadAsset(3, file)).rejects.toThrow(/upload failed/i);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("surfaces the server's validation error from complete", async () => {
    mockApi(400);
    const file = new File([new Uint8Array(4)], "a.png", { type: "image/png" });

    await expect(uploadAsset(3, file)).rejects.toMatchObject({ status: 400 });
  });
});
