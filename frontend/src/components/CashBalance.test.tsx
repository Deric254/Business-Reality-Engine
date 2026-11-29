import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ me: vi.fn(), update: vi.fn() }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<typeof import("../api/client")>()), tenantApi: api }));

import { CashBalance } from "./CashBalance";

const settings = (cash_balance: number | null, cash_balance_at: string | null) => ({ id: "t", name: "n", timezone: "UTC", base_currency: "KES", country: null, language: "en", area: null, share_alerts_with_advisor: false, cash_balance, cash_balance_at });
const daysAgo = (n: number) => new Date(Date.now() - n * 86400000).toISOString().replace("Z", "");

beforeEach(() => vi.resetAllMocks());

describe("Cash in hand", () => {
  it("saves what the owner types, in plain numbers, and says when it was saved", async () => {
    api.me.mockResolvedValue(settings(null, null));
    api.update.mockResolvedValue(settings(50000, daysAgo(0)));
    render(<CashBalance />);
    await userEvent.type(await screen.findByLabelText("Cash balance"), "50,000");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(api.update).toHaveBeenCalledWith({ cash_balance: 50000 });
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect(screen.getByText(/Saved today\./)).toBeInTheDocument();
  });

  it("refuses something that is not a number without asking the server", async () => {
    api.me.mockResolvedValue(settings(null, null));
    render(<CashBalance />);
    await userEvent.type(await screen.findByLabelText("Cash balance"), "lots");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Type the amount as a number");
    expect(api.update).not.toHaveBeenCalled();
  });

  it("warns when the saved amount is old, and can clear it", async () => {
    api.me.mockResolvedValue(settings(8000, daysAgo(20)));
    api.update.mockResolvedValue(settings(null, null));
    render(<CashBalance />);
    expect(await screen.findByText(/20 days ago, so it may be out of date/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(api.update).toHaveBeenCalledWith({ cash_balance: null });
    await vi.waitFor(() => expect(screen.queryByRole("button", { name: "Clear" })).toBeNull());
    expect(screen.getByLabelText("Cash balance")).toHaveValue("");
  });
});
