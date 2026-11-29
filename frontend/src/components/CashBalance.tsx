import { useEffect, useState, type FormEvent } from "react";
import { ApiError, tenantApi } from "../api/client";
import { inputCls, primaryCls } from "./ui";

const STALE_DAYS = 14;

/** What the owner has in hand (till, bank, mobile money). BRE cannot see it, so it is only ever what they say here; "how long will my cash last" uses it. */
export function CashBalance() {
  const [value, setValue] = useState("");
  const [saved, setSaved] = useState<{ amount: number; at: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [ok, setOk] = useState(false);
  const [now] = useState(() => Date.now());      // read once, so the age shown does not change while the screen is open

  const take = (t: { cash_balance: number | null; cash_balance_at: string | null }) => {
    const s = t.cash_balance !== null && t.cash_balance_at ? { amount: t.cash_balance, at: t.cash_balance_at } : null;
    setSaved(s); setValue(s ? String(s.amount) : "");
  };
  useEffect(() => { tenantApi.me().then(take).catch(() => undefined); }, []);

  async function save(e: FormEvent) {
    e.preventDefault(); setBusy(true); setErr(null); setOk(false);
    const amount = Number(value.replace(/,/g, ""));
    if (value.trim() === "" || !Number.isFinite(amount)) { setErr("Type the amount as a number, for example 50000."); setBusy(false); return; }
    try { take(await tenantApi.update({ cash_balance: amount })); setOk(true); }
    catch (x) { setErr(x instanceof ApiError ? x.message : "Something went wrong. Try again."); }
    finally { setBusy(false); }
  }
  async function clear() {
    setBusy(true); setErr(null); setOk(false);
    try { take(await tenantApi.update({ cash_balance: null })); }
    catch (x) { setErr(x instanceof ApiError ? x.message : "Something went wrong. Try again."); }
    finally { setBusy(false); }
  }

  const days = saved ? Math.max(Math.floor((now - new Date(saved.at.endsWith("Z") ? saved.at : saved.at + "Z").getTime()) / 86400000), 0) : 0;
  return (
    <section aria-labelledby="cash">
      <h2 id="cash" className="text-base font-semibold mb-1">Cash in hand</h2>
      <p className="text-sm text-ink-muted mb-4">What you have in the till, bank and mobile money together. We cannot see it, so this is only what you tell us. It lets you ask "how long will my cash last" without typing it each time. Update it when it changes.</p>
      <form onSubmit={save} className="flex gap-2 max-w-xl">
        <input aria-label="Cash balance" inputMode="decimal" value={value} onChange={(e) => { setValue(e.target.value); setOk(false); }} placeholder="50000" className={inputCls} />
        <button disabled={busy || value.trim() === (saved ? String(saved.amount) : "")} className={`${primaryCls} px-5`}>{busy ? "Saving…" : "Save"}</button>
        {saved && <button type="button" disabled={busy} onClick={clear} className="text-sm underline px-2">Clear</button>}
      </form>
      {saved && <p className={`text-xs mt-2 ${days >= STALE_DAYS ? "text-critical" : "text-ink-muted"}`}>{days >= STALE_DAYS ? `You saved this ${days} days ago, so it may be out of date. ` : ""}Saved {days === 0 ? "today" : `${days} day${days === 1 ? "" : "s"} ago`}.</p>}
      {err && <p role="alert" className="text-sm text-critical mt-2">{err}</p>}
      {ok && <p role="status" className="text-sm text-opportunity mt-2">Saved.</p>}
    </section>
  );
}
