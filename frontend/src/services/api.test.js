import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SESSION_EXPIRED_EVENT, apiRequest, clearAccessToken, errorMessage, saveAccessToken } from "./api";

describe("apiRequest", () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.unstubAllGlobals();
  });

  it("sends the stored bearer token and serializes request data", async () => {
    saveAccessToken("session-token");
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    await expect(apiRequest("/auth/me", { method: "POST", body: { email: "hr@example.com" } })).resolves.toEqual({ ok: true });
    expect(fetch.mock.calls[0][1].headers.get("Authorization")).toBe("Bearer session-token");
    expect(fetch.mock.calls[0][1].body).toBe(JSON.stringify({ email: "hr@example.com" }));
  });

  it("surfaces API validation errors and clears session only when explicitly requested", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "Invite code expired" }), { status: 400 }));
    vi.stubGlobal("fetch", fetch);
    await expect(apiRequest("/auth/signup", { method: "POST", body: {} })).rejects.toThrow("Invite code expired");
    saveAccessToken("token");
    clearAccessToken();
    expect(sessionStorage.getItem("hrms_access_token")).toBeNull();
  });
});

function reply(status, body) {
  return Promise.resolve({ ok: false, status, json: () => Promise.resolve(body) });
}

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe("errorMessage", () => {
  it("turns a validation error list into readable text", () => {
    const body = { detail: [
      { loc: ["body", "date_of_exit"], msg: "Value error, The exit date is before joining." },
      { loc: ["query", "month"], msg: "String should match pattern" }
    ] };
    expect(errorMessage(body)).toBe("date_of_exit: The exit date is before joining.; month: String should match pattern");
  });

  it("keeps string details and falls back for anything else", () => {
    expect(errorMessage({ detail: "Not found" })).toBe("Not found");
    expect(errorMessage({})).toBe("The request could not be completed.");
  });
});

describe("apiRequest session expiry", () => {
  it("ends the session on a 401 from a signed-in request", async () => {
    sessionStorage.setItem("hrms_access_token", "expired");
    vi.stubGlobal("fetch", vi.fn(() => reply(401, { detail: "Session expired" })));
    const listener = vi.fn();
    window.addEventListener(SESSION_EXPIRED_EVENT, listener);
    await expect(apiRequest("/employees")).rejects.toMatchObject({ status: 401, message: "Session expired" });
    window.removeEventListener(SESSION_EXPIRED_EVENT, listener);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem("hrms_access_token")).toBeNull();
  });

  it("leaves a failed sign-in alone", async () => {
    vi.stubGlobal("fetch", vi.fn(() => reply(401, { detail: "Wrong email or password" })));
    const listener = vi.fn();
    window.addEventListener(SESSION_EXPIRED_EVENT, listener);
    await expect(apiRequest("/auth/login", { method: "POST", body: {} })).rejects.toThrow("Wrong email or password");
    window.removeEventListener(SESSION_EXPIRED_EVENT, listener);
    expect(listener).not.toHaveBeenCalled();
  });
});
