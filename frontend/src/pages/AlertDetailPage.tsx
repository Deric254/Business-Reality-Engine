import { useCallback, useEffect, useState } from "react";
import { useParams, useSearchParams, Link } from "react-router-dom";
import type { AlertDetail } from "../api/client";
import { api } from "../api/client";
import { Shell } from "../components/Shell";
import { Card, Skeleton } from "../components/ui";
import { SEVERITY_COLOR, SEVERITY_LABEL, SEVERITY_TEXT, SEVERITY_TINT, timeAgo } from "../lib/severity";
import { useOnLiveChange } from "../lib/liveContext";

/** What each answer means on screen: its own colour, a short status for the header, and whether it clears the alert from the open list.
 *  The alert's impact colour (critical, high, ...) is never replaced: it stays on the badge and the left bar. */
const ACTIONS = [
  { state: "investigating", label: "I'm looking into it", status: "Being looked into", color: "#1b4f8a", tint: "#eef4fb", clears: false },
  { state: "action_taken", label: "We're acting on it", status: "Action under way", color: "#1b5a54", tint: "#e1eeeb", clears: false },
  { state: "resolved", label: "Already handled", status: "Handled", color: "#146c3e", tint: "#edf8f1", clears: true },
  { state: "dismissed", label: "Not relevant", status: "Marked not relevant", color: "#46524d", tint: "#eef0ec", clears: true },
];
const WAITING = { status: "Waiting for your response", color: "#8a5a00", tint: "#fef8e1", clears: false };
/** Older or automatic states map onto the four answers above. */
const FAMILY: Record<string, string> = { acknowledged: "investigating", action_planned: "action_taken", monitoring: "action_taken", false_positive: "dismissed" };
const answerFor = (state: string) => ACTIONS.find((a) => a.state === (FAMILY[state] ?? state));

function Body({ alertId, tenantId }: { alertId: string; tenantId: string }) {
  const [alert, setAlert] = useState<AlertDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [updating, setUpdating] = useState(false);

  const load = useCallback(() => api.getAlertDetail(alertId, tenantId).then(setAlert), [alertId, tenantId]);
  useOnLiveChange(() => { load().catch(() => undefined); });       // detection may resolve or update this alert while it is open
  useEffect(() => {
    let current = true;                  // ignore an answer that arrives after the person has moved to another alert
    setAlert(null); setError(null);
    load().catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [load]);

  const [saving, setSaving] = useState<string | null>(null);        // the answer being saved right now
  const [saved, setSaved] = useState<string | null>(null);         // what to tell the person once it is saved

  const takeAction = async (state: string) => {
    if (!alert || updating) return;
    const before = alert.state;
    setUpdating(true); setSaving(state); setSaved(null); setError(null);
    setAlert({ ...alert, state });                                  // show the change at once; it is put back if saving fails
    try {
      await api.updateAlertState(alertId, tenantId, state);
      const a = answerFor(state);
      setSaved(a?.clears ? "Cleared. It no longer counts as open." : state === "detected" ? "Reopened. It counts as open again." : `Saved. Marked: ${a?.status ?? state}.`);
      await load().catch(() => undefined);                         // the save worked; a failed refresh keeps what is on screen
    } catch (e) {
      setAlert((cur) => (cur ? { ...cur, state: before } : cur));
      setError((e as Error).message);
    } finally { setUpdating(false); setSaving(null); }
  };

  if (error && !alert) return <p role="alert" className="text-sm text-critical">{error}</p>;
  if (!alert) return <div className="space-y-4"><Skeleton className="h-10 w-2/3" /><Skeleton className="h-24" /><Skeleton className="h-32" /></div>;

  const sev = alert.severity;
  const answer = answerFor(alert.state);
  const status = answer ?? WAITING;
  const cleared = !!answer?.clears;
  return (
    <article className="space-y-7 max-w-3xl">
      <Link to="/alerts" className="text-sm font-medium text-info hover:underline">Back to all alerts</Link>

      <header className="space-y-3 border-l-4 pl-4 sm:pl-5" style={{ borderColor: SEVERITY_COLOR[sev] }}>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <span className="inline-flex items-center text-xs font-semibold rounded-full px-2.5 py-0.5" style={{ color: SEVERITY_TEXT[sev], backgroundColor: SEVERITY_TINT[sev] }}>{SEVERITY_LABEL[sev]}</span>
          <span data-testid="alert-status" className="inline-flex items-center gap-1.5 text-xs font-semibold rounded-full px-2.5 py-0.5 border" style={{ color: status.color, backgroundColor: status.tint, borderColor: status.color }}>
            <span aria-hidden className="inline-block w-1.5 h-1.5 rounded-full" style={{ background: status.color }} />{status.status}
          </span>
          <span className="text-sm text-ink-muted">Detected {timeAgo(alert.created_at)}</span>
          {alert.escalated && !answer && <span className="text-sm font-semibold text-high">Not yet reviewed: nobody has responded to this yet</span>}
        </div>
        <h1 className={`display text-3xl sm:text-4xl ${cleared ? "text-ink-muted" : ""}`}>{alert.title}</h1>
        <p className="text-lg text-ink-muted leading-relaxed">{alert.what_happened}</p>
        {alert.related.length > 0 && (
          <div className="text-sm text-ink-muted">Also open about the same records:
            <ul className="mt-1 space-y-0.5">{alert.related.map((r) => (
              <li key={r.id}><Link className="text-info underline" to={`/alert/${r.id}?tenant=${tenantId}`}>{r.title}</Link></li>
            ))}</ul>
          </div>
        )}
      </header>

      {cleared && (
        <div role="status" className="flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3" style={{ borderColor: status.color, backgroundColor: status.tint, color: status.color }}>
          <div className="text-sm"><span className="font-semibold">Cleared from your open alerts.</span> <span className="text-ink-text">It stays in your records under Closed.</span></div>
          <div className="flex items-center gap-3 text-sm font-medium">
            <button type="button" onClick={() => takeAction("detected")} disabled={updating} className="underline underline-offset-2 hover:no-underline disabled:opacity-60">Reopen</button>
            <Link to="/alerts" className="underline underline-offset-2 hover:no-underline">Back to open alerts</Link>
          </div>
        </div>
      )}

      {alert.recommended_action && (
        <Card accent="#1b5a54" className="!bg-info-soft/50">
          <div className="font-semibold">What to do next</div>
          <p className="mt-1 text-ink-text">{alert.recommended_action}</p>
        </Card>
      )}

      {alert.ai_summary && (
        <Card><div className="font-semibold mb-1">In plain words</div><p className="leading-relaxed">{alert.ai_summary}</p></Card>
      )}

      {alert.possible_drivers.length > 0 && (
        <section className="space-y-2">
          <h2 className="text-xl font-semibold tracking-tight">What is likely behind it</h2>
          {alert.possible_drivers.map((d, i) => (
            <div key={i} className="bg-panel border border-border rounded-xl px-4 py-3" style={{ boxShadow: "inset 4px 0 0 #a8400a" }}>
              <div className="font-semibold">{d.driver}</div>
              <div className="text-sm text-ink-muted mt-0.5">{d.evidence}</div>
            </div>
          ))}
        </section>
      )}

      {alert.ruled_out.length > 0 && (
        <section className="space-y-2">
          <h2 className="text-xl font-semibold tracking-tight">What we checked and ruled out</h2>
          {alert.ruled_out.map((d, i) => (
            <div key={i} className="bg-panel/70 border border-border rounded-xl px-4 py-3">
              <div className="font-medium">{d.driver.replace(" (ruled out)", "")}</div>
              <div className="text-sm text-ink-muted mt-0.5">{d.evidence}</div>
            </div>
          ))}
        </section>
      )}

      {alert.historical_experience.length > 0 && (
        <section className="space-y-2">
          <h2 className="text-xl font-semibold tracking-tight">The last times this happened</h2>
          {alert.historical_experience.map((h) => (
            <div key={h.case_id} className="bg-panel border border-border rounded-xl px-4 py-3">
              <div className="text-sm text-ink-muted">
                {new Date(h.when.endsWith("Z") ? h.when : h.when + "Z").toLocaleDateString("en-KE", { day: "numeric", month: "long", year: "numeric" })}
                {h.decision ? `: you chose to ${h.decision.replace(/_/g, " ")}` : ""}
              </div>
              {h.intervention && <div className="mt-0.5">{h.intervention}</div>}
              {h.outcome && <div className="text-sm text-ink-muted mt-0.5">{h.outcome}{h.attribution_confidence ? ` (we can only say this is ${h.attribution_confidence} confidence that your action caused it)` : ""}</div>}
            </div>
          ))}
        </section>
      )}

      <section className="grid grid-cols-2 gap-4 max-w-md">
        <div><div className="text-sm text-ink-muted">How sure we are</div><div className="figure text-2xl">{alert.confidence !== null ? `${(alert.confidence * 100).toFixed(0)}%` : "n/a"}</div><div className="text-xs text-ink-muted mt-0.5">Higher when there is more history to compare with.</div></div>
        <div><div className="text-sm text-ink-muted">How up to date your data is</div><div className="figure text-2xl">{alert.data_coverage_pct !== null ? `${alert.data_coverage_pct.toFixed(0)}%` : "n/a"}</div><div className="text-xs text-ink-muted mt-0.5">Lower when a data source has gone quiet.</div></div>
      </section>

      <section className="space-y-2 border-t border-border pt-6">
        <h2 className="text-xl font-semibold tracking-tight">Where are you with this?</h2>
        <p className="text-sm text-ink-muted">We keep a record of what you did and what followed.</p>
        <div role="group" aria-label="Where you are with this alert" className="flex gap-2 flex-wrap pt-1">
          {ACTIONS.map((a) => {
            const on = answer?.state === a.state;
            const busy = saving === a.state;
            return (
              <button key={a.state} type="button" aria-pressed={on} disabled={updating && !busy}
                onClick={() => { if (!on) takeAction(a.state); }}
                className={`text-sm font-medium px-3.5 py-2 max-lg:py-2.5 border rounded-sm shadow-sm hover:shadow disabled:opacity-50 disabled:shadow-none ${on ? "text-white cursor-default" : "bg-panel border-field text-ink-text hover:bg-(--tint) hover:border-(--c)"}`}
                style={{ "--tint": a.tint, "--c": a.color, ...(on ? { backgroundColor: a.color, borderColor: a.color } : {}) } as React.CSSProperties}>
                {busy ? "Saving…" : on ? `✓ Marked: ${a.label}` : a.label}
              </button>
            );
          })}
        </div>
        <p role="status" aria-live="polite" className={`text-sm pt-1 ${saved ? "text-opportunity font-medium" : "sr-only"}`}>{saved}</p>
        {error && <p role="alert" className="text-sm text-critical">{error}</p>}
      </section>
    </article>
  );
}

export function AlertDetailPage() {
  const { alertId } = useParams<{ alertId: string }>();
  const [sp] = useSearchParams();
  return <Shell>{(tenant) => <Body alertId={alertId ?? ""} tenantId={sp.get("tenant") || tenant.id} />}</Shell>;
}
