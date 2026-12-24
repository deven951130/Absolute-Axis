// 執行：node --import ./test/cf-workers-shim.mjs --test test/   （在 esp32/power_worker 底下）
import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { verifyAccessJwt, deviceAuthorized, timingSafeEqualStr, _resetJwksCache } from "../auth.js";
import worker from "../worker.js";

const TEAM = "unit-test.cloudflareaccess.com";
const AUD = "test-aud-tag";
const ENV = { ACCESS_TEAM_DOMAIN: TEAM, ACCESS_AUD: AUD, DEVICE_TOKEN: "dev-token-for-tests" };

const enc = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");

async function makeKey(kid) {
  const kp = await crypto.subtle.generateKey(
    { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" },
    true, ["sign", "verify"]);
  const jwk = await crypto.subtle.exportKey("jwk", kp.publicKey);
  return { kid, privateKey: kp.privateKey, jwk: { kty: jwk.kty, n: jwk.n, e: jwk.e, kid, alg: "RS256" } };
}

async function sign(key, payload, header = {}) {
  const h = enc({ alg: "RS256", kid: key.kid, typ: "JWT", ...header });
  const p = enc(payload);
  const sig = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", key.privateKey, new TextEncoder().encode(`${h}.${p}`));
  return `${h}.${p}.${Buffer.from(sig).toString("base64url")}`;
}

const now = () => Math.floor(Date.now() / 1000);
const goodPayload = () => ({ iss: `https://${TEAM}`, aud: [AUD], exp: now() + 300, iat: now(), email: "x@example.com" });

let keyA, keyB, served, fetchCount;
const fakeFetch = async (url) => {
  fetchCount++;
  assert.equal(url, `https://${TEAM}/cdn-cgi/access/certs`);
  return new Response(JSON.stringify({ keys: served.map((k) => k.jwk) }), { status: 200 });
};
const req = (token, path = "https://power.example/api/status", init = {}) =>
  new Request(path, { ...init, headers: { ...(token ? { "cf-access-jwt-assertion": token } : {}), ...(init.headers || {}) } });

beforeEach(async () => {
  _resetJwksCache();
  keyA ??= await makeKey("kid-a");
  keyB ??= await makeKey("kid-b");
  served = [keyA];
  fetchCount = 0;
});

test("有效 JWT 通過", async () => {
  const r = await verifyAccessJwt(req(await sign(keyA, goodPayload())), ENV, fakeFetch);
  assert.equal(r.ok, true);
  assert.equal(r.payload.email, "x@example.com");
});

test("aud 為字串也接受", async () => {
  const r = await verifyAccessJwt(req(await sign(keyA, { ...goodPayload(), aud: AUD })), ENV, fakeFetch);
  assert.equal(r.ok, true);
});

test("公鑰快取：連續兩次只抓一次 certs", async () => {
  const t = await sign(keyA, goodPayload());
  await verifyAccessJwt(req(t), ENV, fakeFetch);
  await verifyAccessJwt(req(t), ENV, fakeFetch);
  assert.equal(fetchCount, 1);
});

test("公鑰輪替：沒看過的 kid 會重抓一次", async () => {
  await verifyAccessJwt(req(await sign(keyA, goodPayload())), ENV, fakeFetch);
  served = [keyA, keyB];
  const r = await verifyAccessJwt(req(await sign(keyB, goodPayload())), ENV, fakeFetch);
  assert.equal(r.ok, true);
  assert.equal(fetchCount, 2);
});

const reject = [
  ["沒有標頭", async () => null, "missing"],
  ["格式錯誤", async () => "abc.def", "malformed"],
  ["alg=none", async () => { const t = await sign(keyA, goodPayload()); const [, p] = t.split("."); return `${enc({ alg: "none", kid: "kid-a" })}.${p}.`; }, "alg"],
  ["HS256", async () => { const t = await sign(keyA, goodPayload(), { alg: "HS256" }); return t; }, "alg"],
  ["未知 kid", async () => sign(keyB, goodPayload()), "unknown-kid"],
  ["簽章被改", async () => { const t = await sign(keyA, goodPayload()); const [h, , s] = t.split("."); return `${h}.${enc({ ...goodPayload(), email: "evil@example.com" })}.${s}`; }, "signature"],
  ["iss 錯", async () => sign(keyA, { ...goodPayload(), iss: "https://other.cloudflareaccess.com" }), "iss"],
  ["aud 錯", async () => sign(keyA, { ...goodPayload(), aud: ["other-aud"] }), "aud"],
  ["已過期", async () => sign(keyA, { ...goodPayload(), exp: now() - 3600 }), "exp"],
  ["沒有 exp", async () => { const p = goodPayload(); delete p.exp; return sign(keyA, p); }, "exp"],
  ["nbf 在未來", async () => sign(keyA, { ...goodPayload(), nbf: now() + 3600 }), "nbf"],
];
for (const [name, mk, reason] of reject) {
  test(`拒絕：${name}`, async () => {
    const r = await verifyAccessJwt(req(await mk()), ENV, fakeFetch);
    assert.equal(r.ok, false);
    assert.equal(r.reason, reason);
  });
}

test("沒設定 ACCESS_TEAM_DOMAIN／ACCESS_AUD 一律拒絕", async () => {
  const t = await sign(keyA, goodPayload());
  assert.equal((await verifyAccessJwt(req(t), { ACCESS_AUD: AUD }, fakeFetch)).reason, "not-configured");
  assert.equal((await verifyAccessJwt(req(t), { ACCESS_TEAM_DOMAIN: TEAM }, fakeFetch)).reason, "not-configured");
});

test("ACCESS_TEAM_DOMAIN 帶 https:// 與結尾斜線也能用", async () => {
  const r = await verifyAccessJwt(req(await sign(keyA, goodPayload())), { ...ENV, ACCESS_TEAM_DOMAIN: `https://${TEAM}/` }, fakeFetch);
  assert.equal(r.ok, true);
});

test("certs 抓不到就拒絕", async () => {
  const bad = async () => new Response("no", { status: 500 });
  const r = await verifyAccessJwt(req(await sign(keyA, goodPayload())), ENV, bad);
  assert.equal(r.reason, "certs-unavailable");
});

test("timingSafeEqualStr", async () => {
  assert.equal(await timingSafeEqualStr("abc", "abc"), true);
  assert.equal(await timingSafeEqualStr("abc", "abd"), false);
  assert.equal(await timingSafeEqualStr("abc", "abcd"), false);
});

test("deviceAuthorized", async () => {
  const d = (h) => new Request("https://power.example/device/sync", { method: "POST", headers: h ? { authorization: h } : {} });
  assert.equal(await deviceAuthorized(d("Bearer dev-token-for-tests"), ENV), true);
  assert.equal(await deviceAuthorized(d("Bearer wrong"), ENV), false);
  assert.equal(await deviceAuthorized(d(null), ENV), false);
  assert.equal(await deviceAuthorized(d("Bearer undefined"), {}), false);
});

// ---- 路由層：用假的 Durable Object stub 檢查驗證有擋在路由前面 ----
function fakeEnv(extra = {}) {
  const calls = [];
  const stub = {
    status: async () => (calls.push("status"), { ok: 1 }),
    queue: async (a) => (calls.push(`queue:${a}`), { ok: true, id: 1 }),
    sync: async () => (calls.push("sync"), { cmd: null }),
  };
  return { calls, env: { ...ENV, ...extra, POWER: { idFromName: () => "id", get: () => stub } } };
}

test("路由：/api/status、/api/power 沒有 JWT 回 403，且不碰 Durable Object", async () => {
  const { calls, env } = fakeEnv();
  const r1 = await worker.fetch(new Request("https://power.example/api/status"), env);
  const r2 = await worker.fetch(new Request("https://power.example/api/power?action=force", { method: "POST" }), env);
  const r3 = await worker.fetch(new Request("https://power.example/api/unknown"), env);
  assert.deepEqual([r1.status, r2.status, r3.status], [403, 403, 403]);
  assert.deepEqual(calls, []);
});

test("路由：/device/* 沒有 token 回 401（包含不存在的路徑）", async () => {
  const { calls, env } = fakeEnv();
  const r1 = await worker.fetch(new Request("https://power.example/device/sync", { method: "POST", body: "{}" }), env);
  const r2 = await worker.fetch(new Request("https://power.example/device/other"), env);
  assert.deepEqual([r1.status, r2.status], [401, 401]);
  assert.deepEqual(calls, []);
});

test("路由：/device/sync 有 token 正常", async () => {
  const { calls, env } = fakeEnv();
  const r = await worker.fetch(new Request("https://power.example/device/sync", {
    method: "POST", body: "{}", headers: { authorization: "Bearer dev-token-for-tests" } }), env);
  assert.equal(r.status, 200);
  assert.deepEqual(calls, ["sync"]);
});

test("路由：/api/status 有效 JWT 正常（用全域 fetch 假 certs）", async () => {
  const orig = globalThis.fetch;
  globalThis.fetch = fakeFetch;
  try {
    const { calls, env } = fakeEnv();
    const r = await worker.fetch(req(await sign(keyA, goodPayload())), env);
    assert.equal(r.status, 200);
    assert.deepEqual(calls, ["status"]);
  } finally {
    globalThis.fetch = orig;
  }
});

test("路由：/api/power 擋掉其他網站送來的請求，本站正常", async () => {
  const orig = globalThis.fetch;
  globalThis.fetch = fakeFetch;
  try {
    const jwt = await sign(keyA, goodPayload());
    const post = (origin) => new Request("https://power.example/api/power?action=press", {
      method: "POST", headers: { "Cf-Access-Jwt-Assertion": jwt, origin } });
    const { calls, env } = fakeEnv();
    assert.equal((await worker.fetch(post("https://evil.example"), env)).status, 403);
    assert.equal((await worker.fetch(post("null"), env)).status, 403);
    assert.deepEqual(calls, []);
    assert.equal((await worker.fetch(post("https://power.example"), env)).status, 200);
    assert.deepEqual(calls, ["queue:press"]);
  } finally {
    globalThis.fetch = orig;
  }
});
