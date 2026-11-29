import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DemoBanner } from "./DemoBanner";
import { AssistantMessage } from "./chat/MessageView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const citations = [
  {
    document_id: "evening-disconnects",
    section_slug: "check-the-connection-history",
    title: "Disconnects at the same time every evening",
    section: "Check the connection history",
  },
];

describe("AssistantMessage", () => {
  it("marks replies a colleague must review", () => {
    render(
      <ul>
        <AssistantMessage content="I've passed it on." kind="approval_pending" citations={[]} />
      </ul>,
    );
    expect(screen.getByText("Waiting for a colleague's review")).toBeTruthy();
  });

  it("shows sources folded, with title and section", () => {
    render(
      <ul>
        <AssistantMessage content="It drops every evening." kind="answer" citations={citations} />
      </ul>,
    );
    const summary = screen.getByText("1 source from the help center");
    const details = summary.closest("details");
    expect(details?.open).toBe(false);
    expect(screen.getByText("Disconnects at the same time every evening")).toBeTruthy();
    expect(screen.getByText("Check the connection history")).toBeTruthy();
    expect(screen.queryByText("Waiting for a colleague's review")).toBeNull();
  });

  it("keeps paragraphs and line breaks from plain text", () => {
    const { container } = render(
      <ul>
        <AssistantMessage content={"First.\n\nSecond line\nThird line"} kind="answer" citations={[]} />
      </ul>,
    );
    const paragraphs = [...container.querySelectorAll("p")].map((p) => p.textContent);
    expect(paragraphs).toEqual(["First.", "Second line\nThird line"]);
  });
});

describe("DemoBanner", () => {
  function stubConfig(scriptedDemo: boolean) {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ scripted_demo: scriptedDemo })),
    );
  }

  it("says so when replies are canned", async () => {
    stubConfig(true);
    render(<DemoBanner />);
    await waitFor(() => expect(screen.getByRole("note").textContent).toContain("canned"));
  });

  it("keeps asking until the API answers, so a canned chat never goes unmarked", async () => {
    vi.useFakeTimers();
    const fetch = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValue(Response.json({ scripted_demo: true }));
    vi.stubGlobal("fetch", fetch);
    render(<DemoBanner />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(screen.getByRole("note").textContent).toContain("canned");
    expect(fetch).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
  });

  it("is absent otherwise", async () => {
    stubConfig(false);
    render(<DemoBanner />);
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.queryByRole("note")).toBeNull();
  });
});
