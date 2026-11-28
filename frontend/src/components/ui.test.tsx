import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { Section } from "./ui";

afterEach(() => { window.location.hash = ""; });

describe("Section", () => {
  it("without collapsible it is the plain section, always showing its content", () => {
    render(<Section title="Plain">body</Section>);
    expect(screen.getByRole("heading", { name: "Plain" })).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByText("body")).toBeVisible();
  });

  it("collapsible starts closed, shows its badge, and opens and closes from the heading", async () => {
    render(<Section title="People" collapsible badge="3 people" hint="Who can sign in">body</Section>);
    const toggle = screen.getByRole("button", { name: /People/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("3 people")).toBeInTheDocument();
    expect(screen.getByText("body")).not.toBeVisible();
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("body")).toBeVisible();
    expect(screen.getByText("Who can sign in")).toBeVisible();
    await userEvent.click(toggle);
    expect(screen.getByText("body")).not.toBeVisible();
  });

  it("defaultOpen starts open", () => {
    render(<Section title="Alerts" collapsible defaultOpen>body</Section>);
    expect(screen.getByText("body")).toBeVisible();
  });

  it("a link to #id opens the section, on arrival and later", () => {
    window.location.hash = "#sq";
    render(<><Section title="Security" collapsible id="sq">first</Section><Section title="AI" collapsible id="ai">second</Section></>);
    expect(screen.getByText("first")).toBeVisible();
    expect(screen.getByText("second")).not.toBeVisible();
    act(() => { window.location.hash = "#ai"; window.dispatchEvent(new HashChangeEvent("hashchange")); });
    expect(screen.getByText("second")).toBeVisible();
  });

  it("bare collapses its content without adding a panel around it", async () => {
    const { container } = render(<Section title="Findings" collapsible bare defaultOpen>body</Section>);
    expect(container.querySelector("section")).not.toHaveClass("border");
    const toggle = screen.getByRole("button", { name: /Findings/ });
    expect(screen.getByText("body")).toBeVisible();
    await userEvent.click(toggle);
    expect(screen.getByText("body")).not.toBeVisible();
  });
});
