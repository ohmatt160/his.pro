import assert from "node:assert/strict";
import test from "node:test";

import handler from "../api/realtime-config.js";

const makeResponse = () => ({
  headers: new Map(),
  statusCode: 200,
  setHeader(name, value) {
    this.headers.set(name.toLowerCase(), value);
  },
  status(statusCode) {
    this.statusCode = statusCode;
    return this;
  },
  json(body) {
    this.body = body;
  },
});

test("derives a direct WSS route without disclosing the backend token", () => {
  process.env.HF_BACKEND_URL = "https://backend.example.test";
  process.env.HF_TOKEN = "must-not-leak";
  delete process.env.HF_REALTIME_WS_URL;
  const response = makeResponse();

  handler({ method: "GET" }, response);

  assert.equal(response.statusCode, 200);
  assert.deepEqual(response.body, {
    url: "wss://backend.example.test/api/v1/realtime/ws",
  });
  assert.equal(JSON.stringify(response.body).includes("must-not-leak"), false);
  assert.equal(response.headers.get("cache-control"), "no-store");
});

test("rejects non-TLS or credential-bearing realtime overrides", () => {
  process.env.HF_BACKEND_URL = "https://backend.example.test";
  process.env.HF_REALTIME_WS_URL = "ws://backend.example.test/api/v1/realtime/ws";
  const response = makeResponse();

  handler({ method: "GET" }, response);

  assert.equal(response.statusCode, 503);
  assert.equal(response.body.code, "REALTIME_NOT_CONFIGURED");
  delete process.env.HF_REALTIME_WS_URL;
});

test("allows only GET", () => {
  const response = makeResponse();
  handler({ method: "POST" }, response);
  assert.equal(response.statusCode, 405);
  assert.equal(response.headers.get("allow"), "GET");
});
