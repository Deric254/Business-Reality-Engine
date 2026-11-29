import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ApiError, connectorApi, importSummary, tenantApi, type ConnectorRow, type DbType, type ImportResult, type Inspection } from "../api/client";
import { API_BASE } from "../api/client";
import { columnLabel, todayISO } from "../lib/columns";
import { FoundPanel } from "./FoundPanel";
import { Card, Notice, btnCls, inputCls, primaryCls } from "./ui";

const errText = (e: unknown) => (e instanceof ApiError ? e.message : "Something went wrong. Try again.");

export type Kind = "sheets" | "file" | "woo" | "shopify" | "sokofiti" | "link" | "webhook" | "database" | "agent" | "sftp" | "email" | "folder";
interface Entry { id: Kind; title: string; blurb: string; type: string; group: string; note?: string }

const CATALOG: Entry[] = [
  { id: "sheets", title: "Google Sheets", blurb: "Paste a share link. Updates are picked up on a schedule.", type: "url", group: "Start here" },
  { id: "file", title: "Excel or CSV file", blurb: "Upload an export from your till, accounting, an M-Pesa statement or any spreadsheet.", type: "file", group: "Start here" },
  { id: "woo", title: "WooCommerce", blurb: "Online shop orders, pulled automatically.", type: "url", group: "Your shop or system", note: "Ready-made setup; not yet tried against a live store, so use Test first." },
  { id: "shopify", title: "Shopify", blurb: "Orders from your Shopify store.", type: "url", group: "Your shop or system", note: "Ready-made setup; not yet tried against a live store, so use Test first." },
  { id: "sokofiti", title: "SokoFiti", blurb: "Your SokoFiti sales and what you paid for leads, read with a key you create in SokoFiti.", type: "url", group: "Your shop or system", note: "Only your own shop is read, read-only. Revoke the key in SokoFiti to stop it at any time." },
  { id: "link", title: "Web link or API", blurb: "Any web address that returns CSV, Excel or JSON, with an optional key or login.", type: "url", group: "Your shop or system" },
  { id: "webhook", title: "Live feed from my own system", blurb: "For developers: your system sends each sale or expense to a private link the moment it happens.", type: "webhook", group: "Your shop or system" },
  { id: "database", title: "Database", blurb: "Read-only query against PostgreSQL, MySQL, SQL Server, Oracle or ODBC.", type: "database", group: "Your shop or system" },
  { id: "sftp", title: "SFTP folder", blurb: "Pick up exported files from an SFTP server.", type: "sftp", group: "Advanced" },
  { id: "email", title: "Email attachments", blurb: "Read reports your system emails to a mailbox.", type: "email", group: "Advanced" },
  { id: "folder", title: "Shared folder", blurb: "Files dropped into your business folder on the server.", type: "shared_folder", group: "Advanced" },
  { id: "agent", title: "Custom helper app", blurb: "For technicians: a small program that reads local files or a database and sends them here. For smePro, Imara and Pharmacy ERP, use \"My business software\" instead.", type: "local_agent", group: "Advanced" },
];

type F = Record<string, string>;

function Field({ label, value, onChange, type = "text", required, placeholder, help, auto }: { label: string; value: string; onChange: (v: string) => void; type?: string; required?: boolean; placeholder?: string; help?: string; auto?: string }) {
  return (
    <label className="block text-sm text-ink-muted">{label}{required && " *"}
      <input className={`${inputCls} mt-1`} type={type} value={value} required={required} placeholder={placeholder} autoComplete={auto ?? "off"} onChange={(e) => onChange(e.target.value)} />
      {help && <span className="block text-xs text-ink-faint mt-1">{help}</span>}
    </label>
  );
}

const MAP_FIELDS: { key: string; label: string; required?: boolean; help?: string }[] = [
  { key: "timestamp", label: "When it happened", required: true, help: "The date, and time if there is one, of each sale or expense." },
  { key: "amount", label: "Amount", help: "The money value of each row." },
  { key: "amount_in", label: "Money in", help: "Use Money in and Money out instead of Amount when your sheet keeps them in separate columns (M-Pesa, bank, debit and credit). Money in counts as sales." },
  { key: "amount_out", label: "Money out", help: "Money paid out. Rows with money out count as expenses." },
  { key: "price", label: "Unit price", help: "Only when there is no total: the amount is worked out as quantity × price." },
  { key: "type", label: "Type of row", help: "A column saying sale or expense. Words like Expense, Purchase or Withdrawal count as expenses." },
  { key: "details", label: "Details", help: "What each payment was for (an M-Pesa statement's Details, a bank's narration). Only used by the box below that leaves out money that is not a cost." },
  { key: "quantity", label: "Quantity", help: "How many units, if your data has it." },
  { key: "currency", label: "Currency", help: "Only if each row carries its own currency. Otherwise use the currency box above." },
  { key: "location", label: "Branch or location", help: "The shop or branch, so locations can be compared." },
  { key: "customer_id", label: "Customer", help: "Who bought, if you record it." },
  { key: "product_id", label: "Product", help: "What was sold, if you record it." },
  { key: "entity_id", label: "Unique record number", help: "Receipt or order number. If you leave it empty, repeated rows are still recognised so nothing counts twice." },
];

function Mapper({ f, set, info, webhook }: { f: F; set: (k: string, v: string) => void; info: Inspection | null; webhook: boolean }) {
  const suffix = webhook ? "_path" : "_col";
  const cols = info?.columns;
  const dateMode = f.date_mode || (f.timestamp_col ? "column" : undefined);       // how this file gets its dates
  const askDate = Boolean(cols) && !webhook;
  return (
    <fieldset className="space-y-3">
      <legend className="font-semibold">{cols ? "Check what each column means" : webhook ? "Where to find each value in what you send" : "What do your columns mean?"}</legend>
      {cols && info?.source === "ai" && <p className="text-sm text-ink-muted">Your AI read the column names and a few sample rows (not the whole file) and suggested these. Change any that are wrong.</p>}
      {cols && info?.source === "rules" && <p className="text-sm text-ink-muted">We matched these from your column names. Change any that are wrong. Connect an AI key in Settings for smarter matching.</p>}
      {webhook && <p className="text-sm text-ink-muted">Use the path into your JSON, for example <code className="bg-ink px-1 rounded">data.amount</code>.</p>}
      <div className="grid sm:grid-cols-2 gap-3">
        <label className="block text-sm text-ink-muted">Each row is a
          <select className={`${inputCls} mt-1`} value={f.entity} onChange={(e) => { set("entity", e.target.value); set("event_type", `${e.target.value}.created`); }}>
            <option value="sale">Sale (money in)</option><option value="expense">Expense (money out)</option>
          </select>
          <span className="block text-xs text-ink-faint mt-1">Pick Expense if the rows are money you paid out.</span></label>
        <Field label="Currency, if the data has none" value={f.default_currency} onChange={(v) => set("default_currency", v.toUpperCase())} help="Three letters, such as KES. Used for rows without their own currency." />
        {askDate && dateMode === undefined && (
          <div className="sm:col-span-2 border border-border rounded-xl p-4 space-y-3" role="group" aria-label="When did these happen?">
            <div><div className="font-semibold">When did these happen?</div><p className="text-sm text-ink-muted mt-1">We couldn't find a date in your file. Every sale or expense needs one, so we can show how your business changes over time.</p></div>
            <div className="flex flex-wrap gap-2">
              <button type="button" className={primaryCls} onClick={() => { set("date_mode", "day"); if (!f.default_date) set("default_date", todayISO()); }}>It's all from one day</button>
              <button type="button" className={btnCls} onClick={() => set("date_mode", "column")}>A column holds the date</button>
            </div>
          </div>
        )}
        {askDate && dateMode === "day" && (
          <label className="block text-sm text-ink-muted sm:col-span-2">All of these happened on *
            <input type="date" required className={`${inputCls} mt-1 max-w-[12rem]`} value={f.default_date ?? ""} max={todayISO()} onChange={(e) => set("default_date", e.target.value)} />
            <span className="block text-xs text-ink-faint mt-1">Every row is dated this day. <button type="button" className="underline" onClick={() => { set("date_mode", "column"); set("default_date", ""); }}>Use a date column instead</button></span>
          </label>
        )}
        {MAP_FIELDS.filter((m) => !(m.key === "timestamp" && askDate && (dateMode === undefined || dateMode === "day"))).map((m) => {
          const k = m.key === "timestamp" ? `timestamp${suffix}` : `${m.key}${suffix}`;
          return (
            <label key={k} className="block text-sm text-ink-muted">{m.key === "product_id" && f.entity === "expense" ? "Category" : m.label}{m.required && !webhook ? " *" : ""}
              {cols ? (
                <select className={`${inputCls} mt-1`} value={f[k] ?? ""} onChange={(e) => set(k, e.target.value)} required={m.required}>
                  <option value="">{m.required ? "Choose a column" : "Not in my data"}</option>
                  {cols.map((c) => <option key={c} value={c}>{columnLabel(c, info)}</option>)}
                </select>
              ) : <input className={`${inputCls} mt-1`} value={f[k] ?? ""} onChange={(e) => set(k, e.target.value)} required={m.required && !webhook} placeholder={webhook ? "data.amount" : "Column name"} />}
              {info?.reasons[k] && <span className="block text-xs text-info mt-1">Why: {info.reasons[k]}</span>}
              {m.help && <span className="block text-xs text-ink-faint mt-1">{m.key === "product_id" && f.entity === "expense" ? "What the money was spent on, such as Wages or Transport." : m.help}</span>}
            </label>
          );
        })}
      </div>
      {!webhook && f.amount_out_col && f.details_col && (
        <div className="space-y-2">
          <label className="block text-sm text-ink-muted">Leave out money-out rows whose details contain
            <input className={`${inputCls} mt-1`} value={f.exclude_words ?? ""} onChange={(e) => set("exclude_words", e.target.value)} placeholder="for example: settlement, transfer to" />
            <span className="block text-xs text-ink-faint mt-1">A statement lists everything that leaves the account, including transfers to your own accounts and settlements, which are not costs of the business. List words that mark them (not case sensitive, separated by commas). Nothing is left out unless you list words, and every upload says how many rows and how much money were left out.</span>
          </label>
          <div className="flex flex-wrap gap-2 items-center text-xs text-ink-faint">Common examples, check them against your statement:
            {["Settlement", "Transfer to", "Withdrawal at agent"].map((w) => (
              <button type="button" key={w} className={btnCls} onClick={() => { const have = (f.exclude_words ?? "").split(",").map((s) => s.trim().toLowerCase()).filter(Boolean); if (!have.includes(w.toLowerCase())) set("exclude_words", [...(f.exclude_words ?? "").split(",").map((s) => s.trim()).filter(Boolean), w].join(", ")); }}>{w}</button>
            ))}
          </div>
        </div>
      )}
    </fieldset>
  );
}

const INTERVALS = [{ v: "", l: "Only when I click Sync" }, { v: "15", l: "Every 15 minutes" }, { v: "60", l: "Every hour" }, { v: "360", l: "Every 6 hours" }, { v: "1440", l: "Once a day" }];

export function ConnectWizard({ tenantId, onClose, onDone, kinds, heading }: { tenantId: string; onClose: () => void; onDone: (created: ConnectorRow, summary: string | null) => void; kinds?: Kind[]; heading?: string }) {
  const [kind, setKind] = useState<Kind | null>(null);
  const [f, setF] = useState<F>({ entity: "sale", event_type: "sale.created", default_currency: "KES", db_type: "postgres", mailbox: "INBOX", file_pattern: "*", use_ssl: "true", auth_type: "none" });
  const [name, setName] = useState("");
  const [interval, setIntervalMin] = useState("60");        // hourly unless changed: a connected source should keep itself current
  const [info, setInfo] = useState<Inspection | null>(null);
  useEffect(() => { tenantApi.me().then((t) => setF((p) => ({ ...p, default_currency: t.base_currency }))).catch(() => {}); }, []);   // the business's own currency, not a guess
  const [file, setFile] = useState<File | null>(null);
  const [dbTypes, setDbTypes] = useState<DbType[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const set = (k: string, v: string) => setF((p) => ({ ...p, [k]: v }));
  const entry = CATALOG.find((c) => c.id === kind) ?? null;

  useEffect(() => { if (kind === "database") connectorApi.dbTypes(tenantId).then(setDbTypes).catch(() => setDbTypes([])); }, [kind, tenantId]);

  /** What SokoFiti gives BRE: items sold are sales; lead fees actually paid are costs. Held or released fees never count. */
  const sokoPreset = (what: string) => what === "costs"
    ? { soko_what: "costs", entity: "expense", event_type: "expense.created", timestamp_col: "settled_at", amount_col: "fee", entity_id_col: "id" }
    : { soko_what: "sales", entity: "sale", event_type: "sale.created", timestamp_col: "sold_at", amount_col: "price", entity_id_col: "id" };

  function pick(k: Kind) {
    setKind(k); setErr(null); setInfo(null); setFile(null);
    setName(CATALOG.find((c) => c.id === k)?.title ?? "");
    if (k === "woo") setF((p) => ({ ...p, auth_type: "basic", paginate: "page", page_size: "100", timestamp_col: "date_created", amount_col: "total", currency_col: "currency", entity_id_col: "id", customer_id_col: "billing.email" }));
    if (k === "sokofiti") setF((p) => ({ ...p, auth_type: "bearer", json_path: "items", paginate: "cursor", ...sokoPreset("sales") }));
    if (k === "shopify") setF((p) => ({ ...p, auth_type: "header", auth_header_name: "X-Shopify-Access-Token", json_path: "orders", timestamp_col: "created_at", amount_col: "total_price", currency_col: "currency", entity_id_col: "id", customer_id_col: "customer.email" }));
  }

  /** The config pieces that are about reaching the source (not the column mapping). */
  function sourceConfig(): Record<string, unknown> {
    const num = (k: string) => (f[k] ? Number(f[k]) : undefined);
    if (kind === "sheets" || kind === "link") return { url: f.url, auth_type: f.auth_type || "none", ...(f.auth_type === "bearer" || f.auth_type === "header" ? { password: f.secret } : {}), ...(f.auth_type === "header" ? { auth_header_name: f.auth_header_name } : {}), ...(f.auth_type === "basic" ? { username: f.username, password: f.secret } : {}), ...(f.json_path ? { json_path: f.json_path } : {}), ...(f.paginate === "page" || f.paginate === "cursor" ? { paginate: f.paginate } : {}) };
    if (kind === "sokofiti") return { url: `${(f.store ?? "").trim().replace(/\/+$/, "")}${f.soko_what === "costs" ? "/v1/export/leads?status=captured" : "/v1/export/listings?status=sold"}`, auth_type: "bearer", password: f.secret, json_path: "items", paginate: "cursor" };
    if (kind === "woo") return { url: `${(f.store ?? "").replace(/\/+$/, "")}/wp-json/wc/v3/orders?status=completed`, auth_type: "basic", username: f.username, password: f.secret, paginate: "page", page_size: 100 };
    if (kind === "shopify") return { url: `https://${(f.store ?? "").replace(/^https?:\/\//, "").replace(/\/+$/, "")}/admin/api/2024-10/orders.json?status=any&limit=250`, auth_type: "header", auth_header_name: "X-Shopify-Access-Token", password: f.secret, json_path: "orders" };
    if (kind === "database") return { db_type: f.db_type, host: f.host ?? "", port: num("port") ?? null, database: f.database ?? "", username: f.username ?? "", password: f.secret ?? "", query: f.query ?? "" };
    if (kind === "sftp") return { host: f.host, port: num("port") ?? 22, username: f.username, password: f.secret, remote_directory: f.remote_directory, file_pattern: f.file_pattern || "*", ...(f.host_key_sha256 ? { host_key_sha256: f.host_key_sha256 } : {}) };
    if (kind === "email") return { imap_host: f.imap_host, imap_port: num("port") ?? 993, use_ssl: f.use_ssl !== "false", username: f.username, password: f.secret, mailbox: f.mailbox || "INBOX", ...(f.from_filter ? { from_filter: f.from_filter } : {}), ...(f.subject_filter ? { subject_filter: f.subject_filter } : {}) };
    if (kind === "folder") return { path: f.path ?? "", file_pattern: f.file_pattern || "*" };
    return {};
  }
  const mappingConfig = () => {
    const out: Record<string, unknown> = {};
    for (const k of Object.keys(f)) if (/(_col|_path)$/.test(k) || k === "entity" || k === "event_type" || k === "default_currency") if (f[k]) out[k] = f[k];
    const words = (f.exclude_words ?? "").split(",").map((s) => s.trim()).filter(Boolean);
    if (out.details_col && words.length) out.exclude_words = words;
    if (!out.timestamp_col && f.date_mode === "day" && f.default_date) out.default_date = f.default_date;       // a file with no date column: one day for all of it
    return out;
  };

  const isPreset = kind === "woo" || kind === "shopify" || kind === "sokofiti";   // these already know their columns
  const canInspect = kind === "sheets" || kind === "link" || kind === "woo" || kind === "shopify" || kind === "sokofiti" || kind === "file";
  const mapped = !canInspect || info != null;
  // Before a file or link is connected it must be dated, and a list with no money in it is not something to connect.
  const hasMoney = ["amount_col", "amount_in_col", "amount_out_col", "price_col"].some((k) => f[k]);
  const dated = Boolean(f.timestamp_col) || (f.date_mode === "day" && Boolean(f.default_date));
  const holdUp = canInspect && info != null && !isPreset
    ? (!dated ? "Say when these happened, above, to continue." : !hasMoney && !f.timestamp_col ? "Pick the column that holds the money first, or connect something else." : null)
    : null;

  async function inspect() {
    setBusy(true); setErr(null);
    try {
      let res: Inspection;
      if (kind === "file") { if (!file) throw new Error("Choose a file first."); res = await connectorApi.inspectFile(tenantId, file); }
      else res = await connectorApi.inspectUrl(tenantId, sourceConfig());
      setInfo(res);
      // Presets already know their columns; for everything else take the detected suggestion.
      const sug = res.suggested_mapping;
      setF((p) => {
        const next = { ...p };
        for (const [k, v] of Object.entries(sug)) if (!isPreset || !p[k]) next[k] = v;
        if (!isPreset) {            // a new file starts afresh: nothing left over from the last one decides how this one is dated
          next.date_mode = "";
          if (!sug.timestamp_col) { next.timestamp_col = ""; next.default_date = ""; }
        }
        return next;
      });
    } catch (x) { setErr(errText(x)); setInfo(null); } finally { setBusy(false); }
  }

  async function connect(e: FormEvent) {
    e.preventDefault(); setBusy(true); setErr(null);
    try {
      const pull = ["url", "database", "sftp", "email", "shared_folder"].includes(entry!.type);
      const config = { ...sourceConfig(), ...mappingConfig() };
      const created = await connectorApi.create({
        tenant_id: tenantId, name: name.trim() || entry!.title, connector_type: entry!.type, config,
        expected_frequency: entry!.type === "webhook" ? "realtime" : pull && interval ? "periodic" : null,
        sync_interval_minutes: pull && interval ? Number(interval) : null,
      });
      let summary: string | null = null;
      try {
        if (kind === "file" && file) {
          const r = await connectorApi.upload(tenantId, created.id, file) as ImportResult;
          summary = importSummary(r, "Imported");
        } else if (entry!.type === "url") {
          const r = await connectorApi.sync(tenantId, created.id, "url") as ImportResult;
          summary = importSummary(r, "Imported");
        }
      } catch (x) {
        await connectorApi.disconnect(tenantId, created.id).catch(() => undefined);     // nothing came in, so do not leave an empty source behind
        throw x;
      }
      onDone(created, summary);
    } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  }

  // ---------- step 1: pick ----------
  if (!entry) {
    const shown = kinds ? CATALOG.filter((c) => kinds.includes(c.id)) : CATALOG;
    const groups = kinds ? [""] : [...new Set(CATALOG.map((c) => c.group))];
    return (
      <Card className="!p-6 space-y-6">
        <div className="flex items-start justify-between gap-3">
          <div><h2 className="display text-2xl">{heading ?? "Where does your data live?"}</h2><p className="text-sm text-ink-muted mt-1">Pick the closest match. You can connect more than one.</p></div>
          <button className={btnCls} onClick={onClose}>Back</button>
        </div>
        {groups.map((g) => (
          <div key={g} className="space-y-2">
            {g && <h3 className="font-semibold text-ink-muted text-sm">{g}</h3>}
            <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
              {shown.filter((c) => !g || c.group === g).map((c) => (
                <button key={c.id} onClick={() => pick(c.id)} className="text-left border border-border rounded-xl p-4 bg-panel hover:border-info hover:bg-info-soft/40 transition-colors">
                  <div className="font-semibold">{c.title}</div>
                  <div className="text-sm text-ink-muted mt-1">{c.blurb}</div>
                </button>
              ))}
            </div>
          </div>
        ))}
      </Card>
    );
  }

  // ---------- step 2+: details, map, finish ----------
  const urlish = entry.type === "url";
  const pull = ["url", "database", "sftp", "email", "shared_folder"].includes(entry.type);
  const needsMapping = entry.type !== "manual";
  const savedAfterInspect = !canInspect || info != null;
  const sheetsHelp = kind === "sheets" && <p className="text-sm text-ink-muted">In Google Sheets choose <strong>Share</strong>, set General access to <strong>Anyone with the link: Viewer</strong>, then copy the link. Only that sheet is read, never your other files.</p>;

  return (
    <Card className="!p-6 space-y-6">
      <div className="flex items-start justify-between gap-3">
        <div><h2 className="display text-2xl">Connect {entry.title}</h2>{entry.note && <p className="text-sm text-ink-muted mt-1">{entry.note}</p>}</div>
        <div className="flex gap-2"><button className={btnCls} onClick={() => { setKind(null); setInfo(null); }}>Back</button><button className={btnCls} onClick={onClose}>Cancel</button></div>
      </div>

      <form onSubmit={connect} className="space-y-6">
        {/* connection details */}
        <div className="space-y-3">
          {sheetsHelp}
          {(kind === "sheets" || kind === "link") && (
            <>
              <Field label={kind === "sheets" ? "Sheet link" : "Web address"} value={f.url ?? ""} onChange={(v) => { set("url", v); setInfo(null); }} required placeholder={kind === "sheets" ? "https://docs.google.com/spreadsheets/d/…" : "https://example.com/sales.csv"} />
              {kind === "link" && (
                <div className="grid sm:grid-cols-2 gap-3">
                  <label className="block text-sm text-ink-muted">Access
                    <select className={`${inputCls} mt-1`} value={f.auth_type} onChange={(e) => { set("auth_type", e.target.value); setInfo(null); }}>
                      <option value="none">Open link, no login</option><option value="bearer">API key (Bearer token)</option><option value="header">API key in a named header</option><option value="basic">Username and password</option>
                    </select></label>
                  {f.auth_type === "header" && <Field label="Header name" value={f.auth_header_name ?? ""} onChange={(v) => set("auth_header_name", v)} placeholder="X-Api-Key" required />}
                  {f.auth_type === "basic" && <Field label="Username" value={f.username ?? ""} onChange={(v) => set("username", v)} required />}
                  {f.auth_type !== "none" && <Field label={f.auth_type === "basic" ? "Password" : "Key"} type="password" value={f.secret ?? ""} onChange={(v) => set("secret", v)} required auto="new-password" />}
                  <Field label="Where the list is in the response (JSON only)" value={f.json_path ?? ""} onChange={(v) => set("json_path", v)} placeholder="orders" help="Leave empty if the response is the list itself." />
                  <label className="block text-sm text-ink-muted">Paging
                    <select className={`${inputCls} mt-1`} value={f.paginate ?? ""} onChange={(e) => set("paginate", e.target.value)}><option value="">One request</option><option value="page">Keep fetching pages (?page=1, 2, 3…)</option><option value="cursor">Follow the next-page cursor (e.g. SokoFiti; needs the list name above)</option></select></label>
                </div>
              )}
            </>
          )}
          {kind === "woo" && (<div className="grid sm:grid-cols-2 gap-3">
            <Field label="Store address" value={f.store ?? ""} onChange={(v) => { set("store", v); setInfo(null); }} required placeholder="https://myshop.co.ke" />
            <div />
            <Field label="Consumer key" value={f.username ?? ""} onChange={(v) => { set("username", v); setInfo(null); }} required help="WooCommerce, Settings, Advanced, REST API, Add key (Read access)." />
            <Field label="Consumer secret" type="password" value={f.secret ?? ""} onChange={(v) => { set("secret", v); setInfo(null); }} required auto="new-password" />
          </div>)}
          {kind === "shopify" && (<div className="grid sm:grid-cols-2 gap-3">
            <Field label="Store domain" value={f.store ?? ""} onChange={(v) => { set("store", v); setInfo(null); }} required placeholder="myshop.myshopify.com" />
            <Field label="Admin API access token" type="password" value={f.secret ?? ""} onChange={(v) => { set("secret", v); setInfo(null); }} required auto="new-password" help="Create a custom app with read_orders access." />
          </div>)}
          {kind === "sokofiti" && (<div className="grid sm:grid-cols-2 gap-3">
            <Field label="SokoFiti address" value={f.store ?? ""} onChange={(v) => { set("store", v); setInfo(null); }} required placeholder="https://api.sokofiti.com" />
            <Field label="Your SokoFiti key" type="password" value={f.secret ?? ""} onChange={(v) => { set("secret", v); setInfo(null); }} required auto="new-password" help="In SokoFiti, create a key under your shop settings. It starts with sfk_." />
            <label className="block text-sm sm:col-span-2">What to bring in
              <select className={`${inputCls} mt-1`} value={f.soko_what ?? "sales"} onChange={(e) => { setF((p) => ({ ...p, ...sokoPreset(e.target.value) })); setInfo(null); }}>
                <option value="sales">Items I sold (as sales)</option><option value="costs">Lead fees I paid (as costs)</option></select>
              <span className="block text-xs text-slate-500 mt-1">Connect it twice to bring in both. Only sold items and paid lead fees are counted; drafts, held or released fees never are.</span></label>
          </div>)}
          {kind === "file" && (
            <div className="space-y-2">
              <input ref={fileRef} type="file" hidden accept=".csv,.xlsx,.json,.xml,.txt,.tsv" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setInfo(null); }} />
              <button type="button" className={btnCls} onClick={() => fileRef.current?.click()}>{file ? "Choose a different file" : "Choose a file"}</button>
              {file && <span className="text-sm ml-3">{file.name}</span>}
              <p className="text-xs text-ink-faint">CSV, Excel, JSON, XML or text, up to 10 MB. You can upload newer files to this source later; rows already imported are skipped.</p>
            </div>
          )}
          {kind === "database" && (
            <div className="grid sm:grid-cols-2 gap-3">
              <label className="block text-sm text-ink-muted">Database type
                <select className={`${inputCls} mt-1`} value={f.db_type} onChange={(e) => set("db_type", e.target.value)}>
                  {(dbTypes.length ? dbTypes : [{ db_type: "postgres", available: true, verified: true, default_port: 5432, notes: "" }]).map((d) => <option key={d.db_type} value={d.db_type} disabled={!d.available}>{d.db_type}{!d.available ? " (not installed here)" : !d.verified ? " (not yet verified)" : ""}</option>)}
                </select></label>
              <Field label={f.db_type === "sqlite" ? "File path in your business folder" : f.db_type === "oracle" ? "Service name" : "Database name"} value={f.database ?? ""} onChange={(v) => set("database", v)} />
              {f.db_type !== "sqlite" && <Field label="Host" value={f.host ?? ""} onChange={(v) => set("host", v)} required={f.db_type !== "odbc"} />}
              {f.db_type !== "sqlite" && <Field label="Port" type="number" value={f.port ?? ""} onChange={(v) => set("port", v)} placeholder={String(dbTypes.find((d) => d.db_type === f.db_type)?.default_port ?? "")} />}
              {f.db_type !== "sqlite" && <Field label="Username (a read-only login)" value={f.username ?? ""} onChange={(v) => set("username", v)} />}
              {f.db_type !== "sqlite" && <Field label="Password" type="password" value={f.secret ?? ""} onChange={(v) => set("secret", v)} auto="new-password" />}
              <label className="block text-sm text-ink-muted sm:col-span-2">Query: one SELECT that returns your rows *
                <textarea className={`${inputCls} mt-1 font-mono`} rows={3} required value={f.query ?? ""} onChange={(e) => set("query", e.target.value)} placeholder="SELECT id, sold_at, total, branch FROM sales WHERE sold_at > now() - interval '7 days'" /></label>
              <p className="text-xs text-ink-faint sm:col-span-2">Passwords are encrypted. Only read-only queries are allowed, and we never write to your database. Use column names from your query in the next section.</p>
            </div>
          )}
          {kind === "sftp" && (<div className="grid sm:grid-cols-2 gap-3">
            <Field label="Host" value={f.host ?? ""} onChange={(v) => set("host", v)} required /><Field label="Port" type="number" value={f.port ?? ""} onChange={(v) => set("port", v)} placeholder="22" />
            <Field label="Username" value={f.username ?? ""} onChange={(v) => set("username", v)} required /><Field label="Password" type="password" value={f.secret ?? ""} onChange={(v) => set("secret", v)} required auto="new-password" />
            <Field label="Remote folder" value={f.remote_directory ?? ""} onChange={(v) => set("remote_directory", v)} required placeholder="/exports" /><Field label="File name pattern" value={f.file_pattern ?? "*"} onChange={(v) => set("file_pattern", v)} placeholder="sales_*.csv" />
            <Field label="Server key fingerprint (recommended)" value={f.host_key_sha256 ?? ""} onChange={(v) => set("host_key_sha256", v)} />
          </div>)}
          {kind === "email" && (<div className="grid sm:grid-cols-2 gap-3">
            <Field label="Mail server (IMAP)" value={f.imap_host ?? ""} onChange={(v) => set("imap_host", v)} required placeholder="imap.example.com" /><Field label="Port" type="number" value={f.port ?? ""} onChange={(v) => set("port", v)} placeholder="993" />
            <Field label="Username" value={f.username ?? ""} onChange={(v) => set("username", v)} required /><Field label="Password" type="password" value={f.secret ?? ""} onChange={(v) => set("secret", v)} required auto="new-password" />
            <Field label="Mailbox" value={f.mailbox ?? "INBOX"} onChange={(v) => set("mailbox", v)} /><Field label="Only from addresses containing" value={f.from_filter ?? ""} onChange={(v) => set("from_filter", v)} />
            <Field label="Only subjects containing" value={f.subject_filter ?? ""} onChange={(v) => set("subject_filter", v)} />
          </div>)}
          {kind === "folder" && (<div className="grid sm:grid-cols-2 gap-3">
            <Field label="Folder inside your business folder" value={f.path ?? ""} onChange={(v) => set("path", v)} required placeholder="exports" /><Field label="File name pattern" value={f.file_pattern ?? "*"} onChange={(v) => set("file_pattern", v)} />
          </div>)}
          {kind === "agent" && <p className="text-sm text-ink-muted">After you connect, you'll get a one-time token. Copy <code className="bg-ink px-1 rounded">agent/reality_agent.py</code> from the project to the shop computer and follow <code className="bg-ink px-1 rounded">agent/README.md</code>. Say below which field in each row holds the amount and the time.</p>}

          {canInspect && (
            <div className="flex items-center gap-3 flex-wrap">
              <button type="button" className={primaryCls} disabled={busy || (kind === "file" && !file)} onClick={inspect}>{busy && !info ? "Checking…" : info ? "Check again" : urlish ? "Test and detect columns" : "Read the file and detect columns"}</button>
              {info && <span className="text-sm text-opportunity font-medium">Connected. We can read your data.</span>}
            </div>
          )}
        </div>

        {info && <FoundPanel info={info} mapping={f} />}
        {needsMapping && savedAfterInspect && <Mapper f={f} set={set} info={info} webhook={entry.type === "webhook" || entry.type === "local_agent"} />}

        {mapped && (
          <div className="grid sm:grid-cols-2 gap-3 border-t border-border pt-5">
            <Field label="Name this source" value={name} onChange={setName} required placeholder="Main till" help="How it appears in your list of sources. Use a name you'll recognise." />
            {pull && <label className="block text-sm text-ink-muted">Check for new data
              <select className={`${inputCls} mt-1`} value={interval} onChange={(e) => setIntervalMin(e.target.value)}>{INTERVALS.map((i) => <option key={i.v} value={i.v}>{i.l}</option>)}</select>
              <span className="block text-xs text-ink-faint mt-1">Every hour is a good start. New rows are added; rows already seen, or already counted from another source, are not counted twice.</span></label>}
          </div>
        )}
        <Notice error={err} />
        {holdUp && <p className="text-sm text-ink-muted" role="status">{holdUp}</p>}
        {mapped && <button className={primaryCls} disabled={busy || holdUp != null}>{busy ? "Connecting…" : kind === "file" || urlish ? "Connect and import" : "Connect source"}</button>}
      </form>
    </Card>
  );
}

export function SecretOnce({ created, onClose }: { created: ConnectorRow; onClose: () => void }): ReactNode {
  const link = created.webhook_url ? `${API_BASE || window.location.origin}${created.webhook_url}` : null;
  return (
    <Card accent="#d4a017">
      <p className="font-semibold">{created.connector_type === "local_agent" ? "Copy this token now. It is shown only once." : "Copy this link now. It is shown only once."}</p>
      <code className="block mt-2 text-xs break-all bg-panel border border-field rounded-sm p-2 select-all">{created.connector_type === "local_agent" ? created.webhook_token : link}</code>
      <p className="text-sm text-ink-muted mt-2">{created.connector_type === "local_agent" ? "Put it in the helper app's config.json." : "Give it to the system that sends your data. It sends each sale or expense to this link. If you lose it, make a new one from Manage; the old one then stops working."}</p>
      <div className="mt-3 flex gap-2"><button className={btnCls} onClick={onClose}>I've saved it</button><Link to="/" className={btnCls}>Go to overview</Link></div>
    </Card>
  );
}
