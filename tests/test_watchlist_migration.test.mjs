// The old browser watch list moves to the local API once. A failed save must not
// delete that local entry: only entries the server confirms (or already holds)
// leave localStorage, and the rest stay for the next attempt.
import { beforeEach, describe, expect, test } from "bun:test";

import * as S from "../services/api/static/store.js";

const LEGACY_KEY = "cardsignal.watch.v1";

function memoryStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    getItem: (key) => (values.has(key) ? values.get(key) : null),
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
  };
}

function jsonResponse(body, ok = true) {
  return {
    ok,
    status: ok ? 200 : 500,
    json: async () => body,
  };
}

beforeEach(() => {
  globalThis.localStorage = memoryStorage();
});

describe("legacy watch-list migration", () => {
  test("keeps a local entry whose save fails and drops the ones saved", async () => {
    const legacy = [
      { card_key: "pokemon:en:sv01:001:normal", name: "Saved Card" },
      { card_key: "pokemon:en:sv01:002:normal", name: "Failed Card" },
    ];
    globalThis.localStorage = memoryStorage({ [LEGACY_KEY]: JSON.stringify(legacy) });

    const server = [];
    const calls = [];
    globalThis.fetch = async (url, options = {}) => {
      const method = options.method || "GET";
      calls.push(`${method} ${url}`);
      if (method === "GET" && url === "/api/v1/watchlist") {
        return jsonResponse({ total: server.length, results: [...server] });
      }
      if (method === "POST" && url === "/api/v1/watchlist") {
        const body = JSON.parse(options.body);
        if (body.card_key === "pokemon:en:sv01:001:normal") {
          server.push({ card_key: body.card_key, name: "Saved Card", alerts: [] });
          return jsonResponse({ card_key: body.card_key, watched: true, total: 1 });
        }
        return jsonResponse({ detail: "save failed" }, false);
      }
      throw new Error(`unexpected request: ${method} ${url}`);
    };

    const body = await S.loadWatchlist(true);

    expect(calls).toEqual([
      "GET /api/v1/watchlist",
      "POST /api/v1/watchlist",
      "POST /api/v1/watchlist",
      "GET /api/v1/watchlist",
    ]);
    expect(body.total).toBe(1);
    expect(S.watchlist().map((card) => card.card_key)).toEqual([
      "pokemon:en:sv01:001:normal",
    ]);
    expect(JSON.parse(globalThis.localStorage.getItem(LEGACY_KEY))).toEqual([legacy[1]]);
  });

  test("keeps a local entry when the save request throws", async () => {
    const legacy = [{ card_key: "pokemon:en:sv01:003:normal", name: "Offline Card" }];
    globalThis.localStorage = memoryStorage({ [LEGACY_KEY]: JSON.stringify(legacy) });

    globalThis.fetch = async (url, options = {}) => {
      const method = options.method || "GET";
      if (method === "GET" && url === "/api/v1/watchlist") {
        return jsonResponse({ total: 0, results: [] });
      }
      if (method === "POST" && url === "/api/v1/watchlist") {
        throw new Error("network down");
      }
      throw new Error(`unexpected request: ${method} ${url}`);
    };

    const body = await S.loadWatchlist(true);

    expect(body.total).toBe(0);
    expect(JSON.parse(globalThis.localStorage.getItem(LEGACY_KEY))).toEqual(legacy);
  });

  test("removes the local key when every entry already exists on the server", async () => {
    const legacy = [{ card_key: "pokemon:en:sv01:001:normal", name: "Already There" }];
    globalThis.localStorage = memoryStorage({ [LEGACY_KEY]: JSON.stringify(legacy) });

    globalThis.fetch = async (url) => {
      if (url === "/api/v1/watchlist") {
        return jsonResponse({
          total: 1,
          results: [{ card_key: "pokemon:en:sv01:001:normal", name: "Already There" }],
        });
      }
      throw new Error(`unexpected request: ${url}`);
    };

    await S.loadWatchlist(true);

    expect(globalThis.localStorage.getItem(LEGACY_KEY)).toBeNull();
  });
});
