import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Button } from "./Button";
import { Alert, Skeleton } from "./Feedback";
import { RadioCard, TextField } from "./Field";

afterEach(cleanup);

describe("Button", () => {
  it("cannot be pressed while loading and keeps its words", () => {
    const press = vi.fn();
    render(
      <Button loading onClick={press}>
        Approving…
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Approving…" });
    fireEvent.click(button);
    expect(press).not.toHaveBeenCalled();
    // The streaming reply is the only busy region on a page (the e2e test relies on it).
    expect(button.getAttribute("aria-busy")).toBeNull();
  });

  it("does not submit a form unless asked to", () => {
    render(<Button>Retry</Button>);
    expect(screen.getByRole("button").getAttribute("type")).toBe("button");
  });
});

describe("form fields", () => {
  it("names an input by its label and describes it by its hint", () => {
    render(<TextField label="Email" hint="Your work address" />);
    const input = screen.getByLabelText("Email");
    const described = input.getAttribute("aria-describedby") ?? "";
    expect(document.getElementById(described)?.textContent).toBe("Your work address");
  });

  it("makes the whole card the radio button's label", () => {
    render(<RadioCard name="s" value="a" label="An outage" detail="In your area" />);
    fireEvent.click(screen.getByText("In your area"));
    expect((screen.getByRole("radio") as HTMLInputElement).checked).toBe(true);
  });
});

describe("feedback", () => {
  it("announces only what the caller asks it to", () => {
    render(
      <Alert tone="danger" role="alert">
        Something failed.
      </Alert>,
    );
    expect(screen.getByRole("alert").textContent).toContain("Something failed.");
  });

  it("says what is loading", () => {
    render(<Skeleton label="Loading the queue" />);
    expect(screen.getByRole("status").textContent).toBe("Loading the queue");
  });
});
