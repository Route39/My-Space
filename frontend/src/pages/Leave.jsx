import { useEffect, useState } from "react";
import { Plus, Check, X } from "lucide-react";
import { toast } from "sonner";
import api, { apiErr } from "@/lib/api";
import LoadError from "@/components/LoadError";
import { useAuth } from "@/context/AuthContext";
import { StatusBadge, Avatar } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger, DialogFooter,
} from "@/components/ui/dialog";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { shortDate, dateStr, timeStr } from "@/lib/format";
import { DayPicker } from "react-day-picker";
import "react-day-picker/dist/style.css";
import { isWithinInterval, startOfDay, endOfDay, parseISO, format } from "date-fns";

const TYPES = ["Casual Leave", "Sick Leave", "Work from Home", "Unpaid Leave", "Other"];

export default function Leave() {
  const { user } = useAuth();
  const isManager = user.role === "admin" || user.role === "team_leader" || user.role === "admin_staff";
  if (isManager) {
    return (
      <div className="space-y-10">
        <StaffLeave />
        <hr className="border-slate-200 border-2 rounded-xl" />
        <ManagerLeave />
      </div>
    );
  }

  return <StaffLeave />;
}

function StaffLeave() {
  const [data, setData] = useState({ balance: null, leaves: [] });
  const [approvedLeaves, setApprovedLeaves] = useState([]);
  const [open, setOpen] = useState(false);
  const [permUse, setPermUse] = useState({ used: 0, limit: 3 });
  const loadPermUse = () => api.get("/leaves/permission-usage").then((r) => setPermUse(r.data)).catch(() => {});
  useEffect(() => { loadPermUse(); }, []);
  const [form, setForm] = useState({ leave_type: "Casual Leave", from_date: "", to_date: "", reason: "", category: "Full Day", half_day_type: "1st Half", permission_hours: "0", permission_minutes: "0", permission_from: "", permission_to: "" });
  const [busy, setBusy] = useState(false);
  const toMin = (t) => { const m = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(t || ""); return m ? +m[1] * 60 + +m[2] : null; };
  const setPermTime = (key, raw) => {
    let v = raw.replace(/\D/g, "").slice(0, 4);
    if (v.length > 2) v = v.slice(0, 2) + ":" + v.slice(2);
    const next = { ...form, [key]: v };
    const a = toMin(next.permission_from), b = toMin(next.permission_to);
    const d = a !== null && b !== null && b > a ? b - a : 0;
    next.permission_hours = String(Math.floor(d / 60)); next.permission_minutes = String(d % 60);
    setForm(next);
  };

  const load = async () => { 
    const { data } = await api.get("/leaves/me"); 
    setData(data); 
    const { data: appData } = await api.get("/leaves/approved");
    setApprovedLeaves(appData);
  };
  const [loadErr, setLoadErr] = useState(false);
  const firstLoad = () => { setLoadErr(false); load().catch(() => setLoadErr(true)); };
  useEffect(() => { firstLoad(); }, []);

  const [permWarn, setPermWarn] = useState(false);
  const [permOk, setPermOk] = useState(false);
  useEffect(() => { if (form.category !== "Permission") { setPermOk(false); setPermWarn(false); } else if (permUse.used >= permUse.limit && !permOk) setPermWarn(true); }, [form.category]);
  const submit = async (confirmed = false) => {
    if (!confirmed && !permOk && form.category === "Permission" && permUse.used >= permUse.limit) { setPermWarn(true); return; }
    setPermWarn(false);
    setBusy(true);
    try {
      const payload = { ...form };
      if (payload.category !== "Full Day") payload.to_date = payload.from_date;
      await api.post("/leaves", payload);
      loadPermUse();
      toast.success("Leave applied");
      setOpen(false);
      setForm({ leave_type: "Casual Leave", from_date: "", to_date: "", reason: "", category: "Full Day", half_day_type: "1st Half", permission_hours: "0", permission_minutes: "0", permission_from: "", permission_to: "" });
      load();
    } catch (e) { toast.error(apiErr(e.response?.data?.detail)); }
    setBusy(false);
  };

  const b = data.balance;
  const available = b ? (b.casual - b.used_casual) + (b.sick - b.used_sick) : 0;
  const used = b ? b.used_casual + b.used_sick : 0;
  const pending = data.leaves.filter((l) => l.status === "Pending").length;

  const overLimit = (() => {
    if (!b || !form.from_date || form.category === "Permission" || !["Casual Leave", "Sick Leave"].includes(form.leave_type)) return false;
    const ym = new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }).slice(0, 7);
    if (form.category === "Half Day") return form.from_date.startsWith(ym) && 0.5 > available;
    let days = 0;
    const d = new Date(form.from_date + "T00:00:00Z"), end = new Date((form.to_date || form.from_date) + "T00:00:00Z");
    for (let i = 0; d <= end && i < 366; i++) { if (d.getUTCDay() !== 0 && d.toISOString().startsWith(ym)) days += 1; d.setUTCDate(d.getUTCDate() + 1); }
    return days > 0 && days > available;
  })();

  // Check for conflicts
  const conflicts = approvedLeaves.filter(l => {
    try {
      if (!form.from_date) return false;
      const fStart = startOfDay(parseISO(form.from_date));
      const fEnd = form.category === "Full Day" && form.to_date ? endOfDay(parseISO(form.to_date)) : endOfDay(parseISO(form.from_date));
      const lStart = startOfDay(parseISO(l.from_date));
      const lEnd = endOfDay(parseISO(l.to_date || l.from_date));
      
      // Check if intervals overlap
      return (fStart <= lEnd && fEnd >= lStart);
    } catch (e) { return false; }
  });

  if (loadErr) return <LoadError onRetry={firstLoad} />;
  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <h1 className="font-heading text-3xl font-bold text-slate-900 tracking-tight">Leave</h1>
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogTrigger asChild>
            <Button data-testid="apply-leave-btn" className="rounded-xl bg-emerald-600 hover:bg-emerald-700 h-10"><Plus className="w-4 h-4 mr-1" /> Apply Leave</Button>
          </DialogTrigger>
          <DialogContent className="rounded-2xl max-w-md">
            <DialogHeader><DialogTitle className="font-heading">Apply Leave</DialogTitle></DialogHeader>
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <Label>Category</Label>
                  <Select value={form.category} onValueChange={(v) => setForm({ ...form, category: v })}>
                    <SelectTrigger className="rounded-xl mt-1"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="Full Day">Full Day</SelectItem>
                      <SelectItem value="Half Day">Half Day</SelectItem>
                      <SelectItem value="Permission">{permUse.used >= permUse.limit ? `Permission` : `Permission (${permUse.limit - permUse.used} of ${permUse.limit} left)`}</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                {form.category !== "Permission" && (<div><Label>Leave type</Label>
                  <Select value={form.leave_type} onValueChange={(v) => setForm({ ...form, leave_type: v })}>
                    <SelectTrigger className="rounded-xl mt-1" data-testid="leave-type"><SelectValue /></SelectTrigger>
                    <SelectContent>{TYPES.map((t) => <SelectItem key={t} value={t}>{t}</SelectItem>)}</SelectContent>
                  </Select>
                </div>)}
              </div>

              {form.category === "Full Day" ? (
                <div className="grid grid-cols-2 gap-3">
                  <div><Label>From</Label><Input type="date" className="rounded-xl mt-1" value={form.from_date} onChange={(e) => setForm({ ...form, from_date: e.target.value })} /></div>
                  <div><Label>To</Label><Input type="date" className="rounded-xl mt-1" value={form.to_date} onChange={(e) => setForm({ ...form, to_date: e.target.value })} /></div>
                </div>
              ) : (
                <div className="grid grid-cols-2 gap-3">
                  <div><Label>Date</Label><Input type="date" className="rounded-xl mt-1" value={form.from_date} onChange={(e) => setForm({ ...form, from_date: e.target.value })} /></div>
                  {form.category === "Half Day" && (
                    <div><Label>Half Type</Label>
                      <Select value={form.half_day_type} onValueChange={(v) => setForm({ ...form, half_day_type: v })}>
                        <SelectTrigger className="rounded-xl mt-1"><SelectValue /></SelectTrigger>
                        <SelectContent><SelectItem value="1st Half">1st Half</SelectItem><SelectItem value="2nd Half">2nd Half</SelectItem></SelectContent>
                      </Select>
                    </div>
                  )}
                  {form.category === "Permission" && (
                    <div className="col-span-full grid grid-cols-3 gap-2">
                      <div><Label>From (24h)</Label><Input inputMode="numeric" placeholder="HH:MM" maxLength={5} className="rounded-xl mt-1" value={form.permission_from} onChange={(e) => setPermTime("permission_from", e.target.value)} /></div>
                      <div><Label>To (24h)</Label><Input inputMode="numeric" placeholder="HH:MM" maxLength={5} className="rounded-xl mt-1" value={form.permission_to} onChange={(e) => setPermTime("permission_to", e.target.value)} /></div>
                      <div><Label>Total Hours</Label><div className="rounded-xl mt-1 h-10 px-3 flex items-center border bg-slate-50 text-sm font-semibold">{(+form.permission_hours || +form.permission_minutes) ? fmtDur(form) : "—"}</div></div>
                    </div>
                  )}
                </div>
              )}

              {overLimit && (
                <div className="bg-red-50 border border-red-200 text-red-700 p-3 rounded-xl text-sm">
                  You have {Math.max(0, available)} of {b.casual} leaves left this month. You can still apply, but this goes over the limit.
                </div>
              )}

              {conflicts.length > 0 && (
                <div className="bg-amber-50 border border-amber-200 text-amber-800 p-3 rounded-xl text-sm">
                  <p className="font-semibold mb-1">Already on leave during these dates:</p>
                  <ul className="list-disc pl-5">
                    {conflicts.map(c => (
                      <li key={c.id}>{c.employee_name} ({shortDate(c.from_date)}{c.category === 'Full Day' && c.from_date !== c.to_date ? ` to ${shortDate(c.to_date)}` : ''})</li>
                    ))}
                  </ul>
                </div>
              )}

              <div><Label>Reason</Label><Textarea className="rounded-xl mt-1" value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></div>
            </div>
            <DialogFooter>
              {permWarn && (<div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 rounded-2xl p-4"><div className="bg-white rounded-2xl p-6 max-w-sm shadow-xl"><h3 className="font-semibold text-lg mb-2">Permission limit reached</h3><p className="text-sm text-slate-600 mb-5">You have already taken {permUse.limit} permissions this month. If you apply this permission, it will be marked as <b>Half Day</b>.</p><div className="flex justify-end gap-2"><Button variant="outline" className="rounded-xl" onClick={() => { setPermWarn(false); setForm((f) => ({ ...f, category: "Full Day" })); }}>Cancel</Button><Button className="rounded-xl bg-amber-600 hover:bg-amber-700" onClick={() => { setPermOk(true); setPermWarn(false); }}>Accept</Button></div></div></div>)}
              <Button data-testid="leave-submit" onClick={() => submit()} disabled={busy || !form.from_date || (form.category === "Permission" && !(+form.permission_hours || +form.permission_minutes)) || (form.category === "Full Day" && !form.to_date)} className="rounded-xl bg-emerald-600 hover:bg-emerald-700">{busy ? "Applying…" : "Apply"}</Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </div>

      <div className="grid grid-cols-3 gap-2 sm:gap-4">
        <div className="rounded-2xl bg-white border border-slate-200 p-5"><p className="text-sm text-slate-400">Available</p><p className="font-heading text-3xl font-bold text-emerald-600 mt-1">{available}</p></div>
        <div className="rounded-2xl bg-white border border-slate-200 p-5"><p className="text-sm text-slate-400">Used</p><p className="font-heading text-3xl font-bold text-slate-700 mt-1">{used}</p></div>
        <div className="rounded-2xl bg-white border border-slate-200 p-5"><p className="text-sm text-slate-400">Pending</p><p className="font-heading text-3xl font-bold text-amber-600 mt-1">{pending}</p></div>
      </div>

      <div className="rounded-2xl bg-white border border-slate-200 overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-100"><h2 className="font-heading font-semibold text-slate-800">My Leave</h2></div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-left text-slate-500 text-xs">
              <th className="font-medium px-5 py-2">Type</th><th className="font-medium px-3 py-2">From</th>
              <th className="font-medium px-3 py-2">To</th><th className="font-medium px-3 py-2">Days</th>
              <th className="font-medium px-5 py-2">Status</th>
            </tr></thead>
            <tbody>
              {data.leaves.length === 0 && <tr><td colSpan={5} className="px-5 py-8 text-center text-slate-400">No leave applied yet</td></tr>}
              {data.leaves.map((l) => (
                <tr key={l.id} className="border-t border-slate-50">
                  <td className="px-5 py-3 font-medium text-slate-700">
                    {l.leave_type}
                    <div className="text-xs text-slate-400 mt-0.5">
                      {l.category}{l.category === "Half Day" ? ` (${l.half_day_type})` : l.category === "Permission" ? ` (${fmtPerm(l)})` : ""}
                    </div>
                    {l.reason && <div className="text-xs text-slate-500 mt-0.5 italic break-words max-w-[220px]">Reason: {l.reason}</div>}
                  </td>
                  <td className="px-3 py-3 text-slate-600">{shortDate(l.from_date)}</td>
                  <td className="px-3 py-3 text-slate-600">{l.category === "Full Day" && l.from_date !== l.to_date ? shortDate(l.to_date) : "-"}</td>
                  <td className="px-3 py-3 text-slate-600">{l.days}</td>
                  <td className="px-5 py-3"><StatusBadge status={l.status} />{l.decided_by && l.status !== "Pending" && <div className="mt-1 text-xs text-slate-500">{l.status} by <b>{l.decided_by}</b>{l.decided_at ? ` · ${new Date(l.decided_at).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}` : ""}</div>}{l.decision_reason && <div className="mt-1 text-xs text-slate-600 italic">Reason: {l.decision_reason}</div>}{l.postponed && l.postponed_from && <div className="mt-1 text-xs text-amber-700">Postponed from {new Date(l.postponed_from).toLocaleDateString("en-IN", { day: "2-digit", month: "short" })}</div>}{l.rejected_days?.length > 0 && <div className="mt-1 text-xs text-red-600">Leave request for {l.rejected_days.map((d) => shortDate(d) + (l.rejected_reasons?.[d] ? ` (Reason: ${l.rejected_reasons[d]})` : "")).join(", ")} was rejected</div>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function ManagerLeave() {
  const [leaves, setLeaves] = useState([]);
  const [missedCheckouts, setMissedCheckouts] = useState([]);
  const [search, setSearch] = useState("");
  const [selectedDate, setSelectedDate] = useState(new Date());

  const load = async () => {
    const { data } = await api.get("/leaves");
    setLeaves(data);
    const { data: missed } = await api.get("/attendance/missed_checkouts").catch(() => ({ data: [] }));
    setMissedCheckouts(missed || []);
  };
  const [loadErr, setLoadErr] = useState(false);
  const firstLoad = () => { setLoadErr(false); load().catch(() => setLoadErr(true)); };
  useEffect(() => { firstLoad(); }, []);

  const [rowReason, setRowReason] = useState({});
  const [rowPP, setRowPP] = useState({});
  const [dayReject, setDayReject] = useState(null);
  const [rejReason, setRejReason] = useState("");
  const rejectDay = async () => {
    const { leave, day } = dayReject;
    try {
      await api.put(`/leaves/${leave.id}/${day ? "reject-date" : "reject"}`, { ...(day ? { date: day } : {}), reason: rejReason.trim() });
      toast.success("Leave rejected");
      load();
    } catch (e) { toast.error(e?.response?.data?.detail || "Reject failed"); }
    setDayReject(null);
  };
  const postponeRow = async (l) => {
    const p = rowPP[l.id] || {};
    if (!p.from) { toast.error("Pick a new date"); return; }
    try {
      await api.put(`/leaves/${l.id}/postpone`, { from_date: p.from, to_date: p.to || p.from, reason: (rowReason[l.id] || "").trim() });
      toast.success("Leave postponed");
      setRowPP((x) => ({ ...x, [l.id]: null })); setRowReason((r) => ({ ...r, [l.id]: "" }));
      load();
    } catch (e) { toast.error(e?.response?.data?.detail || "Postpone failed"); }
  };
  const act = async (id, action, reason = "") => {
    try {
      await api.put(`/leaves/${id}/${action}`, { reason: (reason || "").trim() });
      toast.success(action === "approve" ? "Leave approved" : "Leave rejected");
      load();
    } catch (e) { toast.error(apiErr(e.response?.data?.detail)); }
  };

  const pending = leaves.filter((l) => l.status === "Pending");
  const others = leaves.filter((l) => l.status !== "Pending");
  // approved leaves per day, counted once instead of again for every calendar cell
  const leaveDots = {};
  others.forEach((l) => {
    if (l.status !== "Approved") return;
    try {
      const d = startOfDay(parseISO(l.from_date)), end = startOfDay(parseISO(l.to_date || l.from_date));
      for (let i = 0; d <= end && i < 366; i++) { const k = d.toDateString(); if (d.getDay() !== 0 || l.category === "Permission") leaveDots[k] = (leaveDots[k] || 0) + 1; d.setDate(d.getDate() + 1); }
    } catch (e) { /* bad date: no dot */ }
  });

  if (loadErr) return <LoadError onRetry={firstLoad} />;
  return (
    <div className="space-y-6">
      <h1 className="font-heading text-3xl font-bold text-slate-900 tracking-tight">Leave Requests</h1>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
        <div className="md:col-span-2 space-y-6">
          <div>
            <p className="text-sm font-medium text-slate-400 mb-2">Pending approval ({pending.length})</p>
            <div className="space-y-2">
              {pending.length === 0 && <div className="rounded-2xl bg-white border border-slate-200 p-8 text-center text-sm text-slate-400">No pending requests</div>}
          {pending.map((l) => {
            // Check for conflicts with approved leaves
            const reqStart = startOfDay(parseISO(l.from_date));
            const reqEnd = endOfDay(parseISO(l.to_date || l.from_date));
            const conflicts = others.filter(other => {
              if (other.status !== "Approved") return false;
              try {
                const oStart = startOfDay(parseISO(other.from_date));
                const oEnd = endOfDay(parseISO(other.to_date || other.from_date));
                return (reqStart <= oEnd && reqEnd >= oStart);
              } catch(e) { return false; }
            });

            return (
              <div key={l.id} className="rounded-2xl bg-white border border-slate-200 p-4 flex flex-col gap-3" data-testid={`leave-req-${l.id}`}>
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-3">
                    <Avatar name={l.employee_name} size={38} />
                    <div>
                      <p className="font-medium text-slate-800">{l.employee_name}</p>
                      <p className="text-xs text-slate-400">
                        {l.leave_type} · {l.category}{l.category === "Half Day" ? ` (${l.half_day_type})` : l.category === "Permission" ? ` (${fmtPerm(l)})` : ""} · {dateStr(l.from_date)}{l.category === "Full Day" && l.from_date !== l.to_date ? ` → ${dateStr(l.to_date)}` : ""}
                      </p>
                      {l.reason && <p className="text-xs text-slate-500 mt-0.5">"{l.reason}"</p>}
                    </div>
                  </div>
                  <div className="flex gap-2">
                    <Button size="sm" onClick={() => act(l.id, "approve")} data-testid={`approve-${l.id}`} className="rounded-xl bg-emerald-600 hover:bg-emerald-700"><Check className="w-4 h-4" /></Button>
                    <Button size="sm" variant="outline" onClick={() => { setRejReason(""); setDayReject({ leave: l, day: null }); }} data-testid={`reject-${l.id}`} className="rounded-xl border-red-200 text-red-600 hover:bg-red-50"><X className="w-4 h-4" /></Button>
                  </div>
                </div>
                {conflicts.length > 0 && (
                  <div className="bg-amber-50 border border-amber-200 text-amber-800 px-3 py-2 rounded-lg text-[11px] font-medium flex items-start gap-1">
                    <span className="shrink-0 mt-0.5">⚠️</span>
                    <span>
                      Conflict: {conflicts.map(c => c.employee_name).join(", ")} {conflicts.length === 1 ? 'is' : 'are'} already on leave during these dates.
                    </span>
                  </div>
                )}
              </div>
            );
          })}
            </div>
          </div>

          <div className="rounded-2xl bg-white border border-slate-200 overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
              <h2 className="font-heading font-semibold text-slate-800">History</h2>
              <Input 
                placeholder="Search staff..." 
                value={search} 
                onChange={(e) => setSearch(e.target.value)} 
                className="w-48 h-8 text-sm rounded-lg"
              />
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="text-left text-slate-500 text-xs">
                  <th className="font-medium px-5 py-2">Employee</th><th className="font-medium px-3 py-2">Type</th>
                  <th className="font-medium px-3 py-2">Dates</th><th className="font-medium px-3 py-2">Days</th>
                  <th className="font-medium px-5 py-2">Status</th>
                </tr></thead>
                <tbody>
                  {others
                    .filter(l => !search || l.employee_name.toLowerCase().includes(search.trim().toLowerCase()))
                    .map((l) => (
                    <tr key={l.id} className="border-t border-slate-50">
                      <td className="px-5 py-3 font-medium text-slate-700">
                        {l.employee_name}
                      </td>
                      <td className="px-3 py-3 text-slate-600">
                        {l.leave_type}
                        <div className="text-xs text-slate-400 mt-0.5">
                          {l.category}{l.category === "Half Day" ? ` (${l.half_day_type})` : l.category === "Permission" ? ` (${fmtPerm(l)})` : ""}
                        </div>
                        {l.reason && <div className="text-xs text-slate-500 mt-0.5 italic break-words max-w-[220px]">Reason: {l.reason}</div>}
                      </td>
                      <td className="px-3 py-3 text-slate-600">
                        {shortDate(l.from_date)}{l.category === "Full Day" && l.from_date !== l.to_date ? ` → ${shortDate(l.to_date)}` : ""}
                      </td>
                      <td className="px-3 py-3 text-slate-600">{l.days}</td>
                      <td className="px-5 py-3"><StatusBadge status={l.status} />{l.decided_by && l.status !== "Pending" && <div className="mt-1 text-xs text-slate-500">{l.status} by <b>{l.decided_by}</b>{l.decided_at ? ` · ${new Date(l.decided_at).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}` : ""}</div>}{l.decision_reason && <div className="mt-1 text-xs text-slate-600 italic">Reason: {l.decision_reason}</div>}{l.postponed && l.postponed_from && <div className="mt-1 text-xs text-amber-700">Postponed from {new Date(l.postponed_from).toLocaleDateString("en-IN", { day: "2-digit", month: "short" })}</div>}{l.rejected_days?.length > 0 && <div className="mt-1 text-xs text-red-600">Leave request for {l.rejected_days.map((d) => shortDate(d) + (l.rejected_reasons?.[d] ? ` (Reason: ${l.rejected_reasons[d]})` : "")).join(", ")} was rejected</div>}{l.status === "Approved" && <div><input value={rowReason[l.id] || ""} onChange={(e) => setRowReason((r) => ({ ...r, [l.id]: e.target.value }))} placeholder="Reason (optional)" className="mt-2 block w-52 h-7 px-2 text-xs rounded-lg border border-slate-200 focus:outline-none focus:ring-1 focus:ring-emerald-500" /><Button size="sm" variant="outline" onClick={() => { setRejReason(rowReason[l.id] || ""); setDayReject({ leave: l, day: null }); setRowReason((r) => ({ ...r, [l.id]: "" })); }} data-testid={`reject-approved-${l.id}`} className="mt-2 h-7 rounded-lg border-red-200 text-red-600 hover:bg-red-50 text-xs"><X className="w-3 h-3 mr-1" />Reject</Button><Button size="sm" variant="outline" onClick={() => setRowPP((x) => ({ ...x, [l.id]: x[l.id] ? null : { from: "", to: "" } }))} className="mt-2 ml-2 h-7 rounded-lg border-amber-200 text-amber-700 hover:bg-amber-50 text-xs">Postpone</Button>{rowPP[l.id] && <div className="mt-2 flex flex-wrap items-end gap-2"><label className="text-[10px] text-slate-600">New from<input type="date" value={rowPP[l.id].from} onChange={(e) => setRowPP((x) => ({ ...x, [l.id]: { ...x[l.id], from: e.target.value } }))} className="block h-7 px-1 text-xs rounded border border-slate-200" /></label>{l.category === "Full Day" && <label className="text-[10px] text-slate-600">New to<input type="date" min={rowPP[l.id].from} value={rowPP[l.id].to} onChange={(e) => setRowPP((x) => ({ ...x, [l.id]: { ...x[l.id], to: e.target.value } }))} className="block h-7 px-1 text-xs rounded border border-slate-200" /></label>}<Button size="sm" onClick={() => postponeRow(l)} className="h-7 rounded-lg bg-amber-600 hover:bg-amber-700 text-xs">Confirm postpone</Button></div>}</div>}{l.status === "Rejected" && <div><input value={rowReason[l.id] || ""} onChange={(e) => setRowReason((r) => ({ ...r, [l.id]: e.target.value }))} placeholder="Reason (optional)" className="mt-2 block w-52 h-7 px-2 text-xs rounded-lg border border-slate-200 focus:outline-none focus:ring-1 focus:ring-emerald-500" /><Button size="sm" variant="outline" onClick={() => { act(l.id, "approve", rowReason[l.id]); setRowReason((r) => ({ ...r, [l.id]: "" })); }} data-testid={`approve-rejected-${l.id}`} className="mt-2 h-7 rounded-lg border-emerald-200 text-emerald-700 hover:bg-emerald-50 text-xs"><Check className="w-3 h-3 mr-1" />Approve</Button><Button size="sm" variant="outline" onClick={() => setRowPP((x) => ({ ...x, [l.id]: x[l.id] ? null : { from: "", to: "" } }))} className="mt-2 ml-2 h-7 rounded-lg border-amber-200 text-amber-700 hover:bg-amber-50 text-xs">Postpone</Button>{rowPP[l.id] && <div className="mt-2 flex flex-wrap items-end gap-2"><label className="text-[10px] text-slate-600">New from<input type="date" value={rowPP[l.id].from} onChange={(e) => setRowPP((x) => ({ ...x, [l.id]: { ...x[l.id], from: e.target.value } }))} className="block h-7 px-1 text-xs rounded border border-slate-200" /></label>{l.category === "Full Day" && <label className="text-[10px] text-slate-600">New to<input type="date" min={rowPP[l.id].from} value={rowPP[l.id].to} onChange={(e) => setRowPP((x) => ({ ...x, [l.id]: { ...x[l.id], to: e.target.value } }))} className="block h-7 px-1 text-xs rounded border border-slate-200" /></label>}<Button size="sm" onClick={() => postponeRow(l)} className="h-7 rounded-lg bg-amber-600 hover:bg-amber-700 text-xs">Confirm postpone</Button></div>}</div>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        {/* Right Column: Calendar */}
        <div className="space-y-4">
          <div className="rounded-2xl bg-white border border-slate-200 p-5 overflow-hidden shadow-sm">
            <h2 className="font-heading font-semibold text-slate-800 mb-4">Calendar</h2>
            <div className="flex flex-col items-center">
              <style>{`
                .rdp { --rdp-cell-size: 38px; margin: 0; }
                .rdp-day_today { color: #059669; font-weight: bold; }
                .rdp-day_selected { background-color: #059669 !important; color: white !important; font-weight: bold; }
              `}</style>
              <DayPicker
                mode="single"
                selected={selectedDate}
                onSelect={setSelectedDate}
                className="bg-slate-50 p-3 rounded-xl shadow-inner border border-slate-100"
                components={{
                  DayContent: (props) => {
                    const { date } = props;
                    const dots = Math.min(3, leaveDots[date.toDateString()] || 0);

                    return (
                      <div className="flex flex-col items-center justify-start h-full w-full relative pt-1">
                        <span className="text-sm">{date.getDate()}</span>
                        <div className="flex flex-wrap justify-center gap-0.5 mt-0.5">
                          {Array.from({ length: dots }, (_, i) => (
                            <div key={i} className="w-1.5 h-1.5 rounded-full bg-emerald-500"></div>
                          ))}
                        </div>
                      </div>
                    );
                  }
                }}
              />
            </div>
          </div>

          {selectedDate && (
            <div className="rounded-2xl bg-white border border-slate-200 p-4 shadow-sm">
              <h3 className="font-semibold text-slate-800 text-sm mb-3">
                Leaves on {shortDate(selectedDate.toISOString())}
              </h3>
              <div className="space-y-2">
                {others.filter((l) => {
                  if (l.status !== "Approved") return false;
                  try {
                    const start = startOfDay(parseISO(l.from_date));
                    const end = endOfDay(parseISO(l.to_date || l.from_date));
                    return (selectedDate.getDay() !== 0 || l.category === "Permission") && isWithinInterval(selectedDate, { start, end });
                  } catch (e) { return false; }
                }).length === 0 ? (
                  <p className="text-xs text-slate-400">No staff on leave this day.</p>
                ) : (
                  others.filter((l) => {
                    if (l.status !== "Approved") return false;
                    try {
                      const start = startOfDay(parseISO(l.from_date));
                      const end = endOfDay(parseISO(l.to_date || l.from_date));
                      return (selectedDate.getDay() !== 0 || l.category === "Permission") && isWithinInterval(selectedDate, { start, end });
                    } catch (e) { return false; }
                  }).map(l => {
                    let stateStr = "";
                    let stateColor = "";
                    try {
                      const today = startOfDay(new Date());
                      const start = startOfDay(parseISO(l.from_date));
                      const end = startOfDay(parseISO(l.to_date || l.from_date));
                      if (end < today) { stateStr = "Completed"; stateColor = "text-slate-400"; }
                      else if (start > today) { stateStr = "Upcoming"; stateColor = "text-blue-500 font-medium"; }
                      else { stateStr = "Ongoing"; stateColor = "text-emerald-500 font-medium"; }
                    } catch(e) {}
                    
                    return (
                      <div key={l.id} className="flex items-center gap-2 p-2 bg-slate-50 rounded-lg">
                        <Avatar name={l.employee_name} size={24} />
                        <div>
                          <p className="text-xs font-medium text-slate-700">{l.employee_name}</p>
                          <p className="text-[10px] text-slate-400">
                            {l.leave_type} 
                            <span className="mx-1">·</span> 
                            {l.category}{l.category === "Half Day" ? ` (${l.half_day_type})` : l.category === "Permission" ? ` (${fmtPerm(l)})` : ""} 
                            {l.category === "Full Day" ? ` (${l.days} ${l.days === 1 ? 'day' : 'days'})` : ""}
                            <span className="mx-1">·</span> 
                            <span className={stateColor}>{stateStr}</span>
                          </p>
                        </div>
                        {!(l.worked_dates || []).includes(format(selectedDate, "yyyy-MM-dd")) && (
                          <Button size="sm" variant="outline" onClick={() => { setRejReason(""); setDayReject({ leave: l, day: format(selectedDate, "yyyy-MM-dd") }); }} className="ml-auto h-7 rounded-lg border-red-200 text-red-600 hover:bg-red-50 text-xs">Reject</Button>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          )}

          {dayReject && (
            <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
              <div className="bg-white rounded-2xl p-6 max-w-sm shadow-xl">
                <p className="text-sm text-slate-700 mb-5">Reject the leave on <b>{shortDate(dayReject.day || dayReject.leave.from_date)}{dayReject.day || dayReject.leave.from_date === dayReject.leave.to_date ? "" : ` to ${shortDate(dayReject.leave.to_date)}`}</b> for <b>{dayReject.leave.employee_name}</b>?</p>
                <Textarea autoFocus className="rounded-xl mb-5" placeholder="Reason (required)" value={rejReason} onChange={(e) => setRejReason(e.target.value)} />
                <div className="flex justify-end gap-2">
                  <Button variant="outline" className="rounded-xl" onClick={() => setDayReject(null)}>No</Button>
                  <Button className="rounded-xl bg-red-600 hover:bg-red-700" disabled={rejReason.trim() === ""} onClick={rejectDay}>Yes</Button>
                </div>
              </div>
            </div>
          )}

          {/* missed Chekout */}
          <div className="rounded-2xl bg-white border border-slate-200 p-5 shadow-sm">
            <h2 className="font-heading font-semibold text-slate-800 mb-3 flex items-center justify-between">
              Missed Checkouts
              <span className="bg-red-100 text-red-600 px-2 py-0.5 rounded-full text-xs">{missedCheckouts.length}</span>
            </h2>
            {missedCheckouts.length === 0 ? (
              <p className="text-sm text-slate-400 text-center py-4">No missed checkouts</p>
            ) : (
              <div className="space-y-3 max-h-80 overflow-y-auto pr-1">
                {missedCheckouts.map((r, i) => (
                  <div key={i} className="flex items-center gap-3 p-3 bg-red-50/50 rounded-xl border border-red-100">
                    <Avatar name={r.employee_name} size={32} />
                    <div className="flex-1 min-w-0">
                      <p className="font-medium text-slate-800 text-sm truncate">{r.employee_name}</p>
                      <p className="text-xs text-slate-500">{shortDate(r.date)}</p>
                    </div>
                    <div className="text-right">
                      <p className="text-[10px] text-slate-400">Marked as</p>
                      <p className="text-xs font-semibold text-red-600">{timeStr(r.check_out)}</p>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function fmtDur(l) { const h = +l.permission_hours || 0; const m = +l.permission_minutes || 0; return ((h ? h + "h" : "") + (m ? (h ? " " : "") + m + "m" : "")) || "0h"; }

function fmtPerm(l) { return fmtDur(l) + (l.permission_from && l.permission_to ? " · " + l.permission_from + "–" + l.permission_to : ""); }
