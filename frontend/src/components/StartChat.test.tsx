import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { loadSession } from "@/lib/session";

import { StartChat } from "./StartChat";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

function stubApi() {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      url.endsWith("/sessions/demo")
        ? Response.json({
            token: "token",
            expires_at: new Date(Date.now() + 3_600_000).toISOString(),
          })
        : Response.json({ id: "th-1" }),
    ),
  );
}

beforeEach(() => {
  sessionStorage.clear();
  push.mockReset();
  window.history.replaceState(null, "", "/");
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("StartChat", () => {
  it("starts a chat, or opens it ready to talk", async () => {
    stubApi();
    render(<StartChat />);
    fireEvent.click(screen.getByRole("button", { name: "Start a demo chat" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/chat"));
    expect(loadSession()?.threadId).toBe("th-1");
    cleanup();

    render(<StartChat />);
    fireEvent.click(screen.getByRole("button", { name: "Start and talk" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/chat?talk=1"));
  });

  it("explains why someone was sent back after their session ended", () => {
    window.history.replaceState(null, "", "/?expired=1");
    render(<StartChat />);
    expect(screen.getByRole("status").textContent).toContain("Your demo session has ended");
  });

  it("says nothing about sessions to a new visitor", () => {
    render(<StartChat />);
    expect(screen.queryByRole("status")).toBeNull();
  });
});
