import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ inspectUrl: vi.fn(), create: vi.fn(), sync: vi.fn(), disconnect: vi.fn(), me: vi.fn(), dbTypes: vi.fn() }));
vi.mock("../api/client", async (original) => ({
  ...(await original<typeof import("../api/client")>()),
  connectorApi: { inspectUrl: api.inspectUrl, create: api.create, sync: api.sync, disconnect: api.disconnect, databaseTypes: api.dbTypes },
  tenantApi: { me: api.me },
}));

import type { Inspection } from "../api/client";
import { ConnectWizard } from "./ConnectWizard";

const QUALITY = { blank_rows: 0, blank_columns: [], unnamed_columns: [], unreadable_dates: 0, unreadable_amounts: 0, rows_without_amount: 0, kind: "transactions" as const };
const inspection = (columns: string[]) => ({ columns, row_count: 2, sample: [], suggested_mapping: {}, source: "rules", reasons: {}, guessed: [], quality: QUALITY }) as unknown as Inspection;

beforeEach(() => {
  vi.resetAllMocks();
  api.me.mockResolvedValue({ base_currency: "KES" });
  api.inspectUrl.mockResolvedValue(inspection(["id", "title", "price", "sold_at"]));
  api.create.mockResolvedValue({ id: "c1", name: "SokoFiti" });
  api.sync.mockResolvedValue({ rows_processed: 2, new_rows: 2, duplicates: 0 });
});

async function open() {
  render(<ConnectWizard tenantId="t1" kinds={["sokofiti"]} onClose={vi.fn()} onDone={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: /SokoFiti/ }));
  await userEvent.type(screen.getByLabelText(/SokoFiti address/), "https://api.example.com/");
  await userEvent.type(screen.getByLabelText(/Your SokoFiti key/), "sfk_secret");
}

describe("SokoFiti in one click", () => {
  it("reads only SOLD items as sales, with the key, cursor paging and the right columns", async () => {
    await open();
    await userEvent.click(screen.getByRole("button", { name: /Test and detect columns/ }));
    await waitFor(() => expect(api.inspectUrl).toHaveBeenCalled());
    expect(api.inspectUrl.mock.calls[0][1]).toMatchObject({ url: "https://api.example.com/v1/export/listings?status=sold", auth_type: "bearer", password: "sfk_secret", json_path: "items", paginate: "cursor" });
    await userEvent.click(await screen.findByRole("button", { name: /Connect and import/ }));
    await waitFor(() => expect(api.create).toHaveBeenCalled());
    const sent = api.create.mock.calls[0][0];
    expect(sent.connector_type).toBe("url");
    expect(sent.config).toMatchObject({ entity: "sale", event_type: "sale.created", timestamp_col: "sold_at", amount_col: "price", entity_id_col: "id", paginate: "cursor" });
    expect(JSON.stringify(sent.config)).not.toContain("soko_what");
  });

  it("switches to lead fees actually PAID, as costs", async () => {
    await open();
    api.inspectUrl.mockResolvedValue(inspection(["id", "fee", "status", "locked_at", "settled_at"]));      // what the leads route really returns
    await userEvent.selectOptions(screen.getByLabelText(/What to bring in/), "costs");
    await userEvent.click(screen.getByRole("button", { name: /Test and detect columns/ }));
    await waitFor(() => expect(api.inspectUrl).toHaveBeenCalled());
    expect(api.inspectUrl.mock.calls[0][1].url).toBe("https://api.example.com/v1/export/leads?status=captured");
    await userEvent.click(await screen.findByRole("button", { name: /Connect and import/ }));
    await waitFor(() => expect(api.create).toHaveBeenCalled());
    expect(api.create.mock.calls[0][0].config).toMatchObject({ entity: "expense", event_type: "expense.created", timestamp_col: "settled_at", amount_col: "fee" });
  });
});
