import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { Excerpt } from "./Excerpt";

afterEach(cleanup);

function html(text: string, section = "Approval"): HTMLElement {
  return render(<Excerpt text={text} section={section} />).container;
}

describe("Excerpt", () => {
  it("reads as text, not as markdown, and does not repeat its section heading", () => {
    const shown = html("## Approval\n\nCredits above **$10** need\napproval.\n\n### Who\n\n- An operator\n  on duty\n- Nobody else");
    expect(shown.textContent).not.toMatch(/[#*]/);
    expect(shown.textContent).not.toContain("Approval");
    expect(shown.querySelector("strong")?.textContent).toBe("$10");
    expect([...shown.querySelectorAll("p")].map((p) => p.textContent)).toEqual([
      "Credits above $10 need approval.",
      "Who",
    ]);
    expect([...shown.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "An operator on duty",
      "Nobody else",
    ]);
  });

  it("keeps numbered steps, tables and code, even when cut off", () => {
    const shown = html("3. Restart\n4. Wait\n\n| Plan | Price |\n|---|---|\n| Fiber 300 | $45 |\n| Fib ...\n\n```\nping 192.168.1.1\n```");
    expect(shown.querySelector("ol")?.getAttribute("start")).toBe("3");
    expect([...shown.querySelectorAll("th")].map((c) => c.textContent)).toEqual(["Plan", "Price"]);
    expect(shown.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(shown.querySelector("pre")?.textContent).toBe("ping 192.168.1.1");
  });

  it("never turns text into markup", () => {
    const shown = html('<img src=x onerror="alert(1)">');
    expect(shown.querySelector("img")).toBeNull();
    expect(shown.textContent).toContain("<img src=x");
  });

  it("leaves a single pair of asterisks as written", () => {
    expect(html("cut off **in the mid ...").textContent).toBe("cut off **in the mid ...");
  });
});
