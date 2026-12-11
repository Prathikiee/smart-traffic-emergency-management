import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import { CameraFeed } from "../src/components/CameraFeed";
import { fetchCameraStatus } from "../src/services/api";
import type { CameraStatusResponse, CityTopology } from "../src/types/contracts";
import {
  buildCameraStreamUrl,
  deriveCameraDisplayState,
  getCameraIntersectionOptions,
  parseCameraStatusResponse,
} from "../src/utils/cameraHelpers";

const SAMPLE_TOPOLOGY: CityTopology = {
  city_name: "MetroGrid-6",
  intersections: [
    {
      intersection_id: "INT-02",
      name: "Central Ave & 2nd St",
      position: { x: 400, y: 400 },
      approaches: [],
    },
    {
      intersection_id: "INT-01",
      name: "Central Ave & 1st St",
      position: { x: 0, y: 400 },
      approaches: [],
    },
  ],
  edges: [],
};

const SAMPLE_STATUS: CameraStatusResponse = {
  total_intersections: 6,
  active_cameras: 1,
  cameras: [
    {
      intersection_id: "INT-01",
      intersection_name: "Central Ave & 1st St",
      has_frame: true,
      latest_source_id: "cam-int01",
      latest_frame_id: 42,
      stream_url: "/api/v1/camera/stream/INT-01",
      ingest_url: "/api/v1/camera/frames/INT-01",
      last_updated: "2026-12-11T10:15:00Z",
      frame_bytes_len: 18432,
      active_viewers: 2,
      sources: [
        {
          source_id: "cam-int01",
          has_frame: true,
          latest_frame_id: 42,
          last_updated: "2026-12-11T10:15:00Z",
          frame_bytes_len: 18432,
          active_viewers: 2,
        },
      ],
    },
    {
      intersection_id: "INT-02",
      intersection_name: "Central Ave & 2nd St",
      has_frame: false,
      latest_source_id: null,
      latest_frame_id: null,
      stream_url: "/api/v1/camera/stream/INT-02",
      ingest_url: "/api/v1/camera/frames/INT-02",
      last_updated: null,
      frame_bytes_len: 0,
      active_viewers: 0,
      sources: [],
    },
  ],
};

test("parseCameraStatusResponse and fetchCameraStatus parse valid API payloads", async () => {
  const parsed = parseCameraStatusResponse(SAMPLE_STATUS);
  assert.equal(parsed.total_intersections, 6);
  assert.equal(parsed.active_cameras, 1);
  assert.equal(parsed.cameras[0].latest_source_id, "cam-int01");
  assert.equal(parsed.cameras[0].latest_frame_id, 42);
  assert.equal(parsed.cameras[1].has_frame, false);

  assert.throws(() => parseCameraStatusResponse({ invalid: true }), /missing cameras array/);

  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () =>
    new Response(JSON.stringify(SAMPLE_STATUS), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    })) as typeof fetch;

  try {
    const fetched = await fetchCameraStatus();
    assert.equal(fetched.active_cameras, 1);
    assert.equal(fetched.cameras[0].sources[0].source_id, "cam-int01");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("camera selection options and MJPEG stream URL construction", () => {
  const options = getCameraIntersectionOptions(SAMPLE_STATUS, SAMPLE_TOPOLOGY);
  assert.deepEqual(
    options.map((o) => o.intersection_id),
    ["INT-01", "INT-02"]
  );
  assert.equal(options[0].has_frame, true);
  assert.equal(options[1].has_frame, false);

  // Default relative Vite proxy URL
  assert.equal(
    buildCameraStreamUrl({ intersectionId: "INT-01" }),
    "/api/v1/camera/stream/INT-01"
  );

  // Source filter & reconnect attempt
  assert.equal(
    buildCameraStreamUrl({
      intersectionId: "INT-01",
      sourceId: "INT-01_E",
      reconnectAttempt: 2,
      baseUrl: "http://127.0.0.1:8000/",
    }),
    "http://127.0.0.1:8000/api/v1/camera/stream/INT-01?source_id=INT-01_E&retry=2"
  );

  // "auto" omits source_id so stream tracks latest active camera without remounting
  assert.equal(
    buildCameraStreamUrl({
      intersectionId: "INT-03",
      sourceId: "auto",
    }),
    "/api/v1/camera/stream/INT-03"
  );
});

test("CameraFeed renders WAITING FOR CAMERA when no frame has arrived", () => {
  const html = renderToStaticMarkup(
    <CameraFeed
      topology={SAMPLE_TOPOLOGY}
      intersections={[]}
      backendConnected={true}
      initialIntersectionId="INT-02"
      initialCameraStatus={SAMPLE_STATUS}
      disablePolling={true}
    />
  );

  assert.match(html, /WAITING FOR CAMERA/);
  assert.doesNotMatch(html, /<img /);
  assert.match(html, /INT-02/);
});

test("CameraFeed renders LIVE MJPEG image stream when frames are available", () => {
  const html = renderToStaticMarkup(
    <CameraFeed
      topology={SAMPLE_TOPOLOGY}
      intersections={[]}
      backendConnected={true}
      initialIntersectionId="INT-01"
      initialSourceId="cam-int01"
      initialCameraStatus={SAMPLE_STATUS}
      initialStreamPhase="live"
      disablePolling={true}
    />
  );

  assert.match(html, /LIVE/);
  assert.match(
    html,
    /<img[^>]+src="\/api\/v1\/camera\/stream\/INT-01\?source_id=cam-int01"/
  );
  assert.match(html, /#42/);
  assert.match(html, /cam-int01/);
});

test("CameraFeed renders ERROR and DISCONNECTED states with Retry Stream control", () => {
  const errState = deriveCameraDisplayState({
    selectedCamera: SAMPLE_STATUS.cameras[0],
    streamPhase: "error",
    statusError: null,
    backendConnected: true,
  });
  assert.equal(errState.status, "ERROR");

  const errorHtml = renderToStaticMarkup(
    <CameraFeed
      topology={SAMPLE_TOPOLOGY}
      intersections={[]}
      backendConnected={true}
      initialIntersectionId="INT-01"
      initialCameraStatus={SAMPLE_STATUS}
      initialStreamPhase="error"
      disablePolling={true}
    />
  );
  assert.match(errorHtml, /STREAM INTERRUPTED/);
  assert.match(errorHtml, /Retry Stream/);
  assert.doesNotMatch(errorHtml, /<img /);

  const disconnectedHtml = renderToStaticMarkup(
    <CameraFeed
      topology={SAMPLE_TOPOLOGY}
      intersections={[]}
      backendConnected={false}
      initialIntersectionId="INT-01"
      initialCameraStatus={SAMPLE_STATUS}
      disablePolling={true}
    />
  );
  assert.match(disconnectedHtml, /DISCONNECTED/);
  assert.match(disconnectedHtml, /Retry Stream/);
});
