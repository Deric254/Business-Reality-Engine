import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ getAlertDetail: vi.fn(), updateAlertState: vi.fn() }));
vi.mock("../api/client", async (original) => ({ ...(await original<typeof import("../api/client")>()), api }));
vi.mock("../components/Shell", () => ({ Shell: ({ children }: { children: (t: unknown) => unknown }) => <>{children({ id: "t1", name: "Shop" }) as never}</> }));
vi.mock("../lib/liveContext", () => ({ useOnLiveChange: () => undefined }));

import { AlertDetailPage } from "./AlertDetailPage";

const ALERT = {
  id: "a1", severity: "critical", state: "detected", title: "Sales fell 40%", what_happened: "It dropped.", confidence: 0.9, data_coverage_pct: 100,
  recommended_action: null, ai_summary: null, related: [], possible_drivers: [], ruled_out: [], historical_experience: [], escalated: true,
  created_at: new Date().toISOString(), updated_at: null,
};
const show = () => render(<MemoryRouter initialEntries={["/alert/a1?tenant=t1"]}><Routes><Route path="/alert/:alertId" element={<AlertDetailPage />} /></Routes></MemoryRouter>);

beforeEach(() => {
  vi.resetAllMocks();
  let state = "detected";
  api.getAlertDetail.mockImplementation(async () => ({ ...ALERT, state }));
  api.updateAlertState.mockImplementation(async (_a: string, _t: string, s: string) => { state = s; return {}; });
});

describe("Where are you with this?", () => {
  it("starts as waiting, keeping the impact colour label", async () => {
    show();
    expect(await screen.findByTestId("alert-status")).toHaveTextContent("Waiting for your response");
    expect(screen.getByText("Critical")).toBeInTheDocument();
    expect(screen.getByText(/Not yet reviewed/)).toBeInTheDocument();
  });

  it("an in-progress answer changes the status, confirms it, and keeps the alert open", async () => {
    show();
    await userEvent.click(await screen.findByRole("button", { name: "I'm looking into it" }));
    await waitFor(() => expect(screen.getByTestId("alert-status")).toHaveTextContent("Being looked into"));
    expect(api.updateAlertState).toHaveBeenCalledWith("a1", "t1", "investigating");
    expect(await screen.findByText(/Saved. Marked: Being looked into/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Marked: I'm looking into it/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText(/Cleared from your open alerts/)).toBeNull();
    expect(screen.queryByText(/Not yet reviewed/)).toBeNull();
    expect(screen.getByText("Critical")).toBeInTheDocument();
  });

  it("handled clears the alert, says so, and can be reopened", async () => {
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Already handled" }));
    expect(await screen.findByText(/Cleared from your open alerts/)).toBeInTheDocument();
    expect(screen.getByTestId("alert-status")).toHaveTextContent("Handled");
    expect(screen.getByText("Critical")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reopen" }));
    await waitFor(() => expect(screen.getByTestId("alert-status")).toHaveTextContent("Waiting for your response"));
    expect(api.updateAlertState).toHaveBeenLastCalledWith("a1", "t1", "detected");
    expect(screen.queryByText(/Cleared from your open alerts/)).toBeNull();
  });

  it("puts the old state back and shows the error when saving fails", async () => {
    api.updateAlertState.mockRejectedValue(new Error("server down"));
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Not relevant" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("server down");
    expect(screen.getByTestId("alert-status")).toHaveTextContent("Waiting for your response");
    expect(screen.queryByText(/Cleared from your open alerts/)).toBeNull();
  });
});
