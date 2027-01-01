import { useState, useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { useLocation } from "react-router-dom";
import api from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import { toast } from "sonner";
import { Check, X, GripHorizontal, CalendarClock, MessageCircle, Send } from "lucide-react";
import { Avatar } from "@/components/common";
import { dateStr } from "@/lib/format";
import { Button } from "@/components/ui/button";

const MARGIN = 8;
const BUBBLE = 56;

const readPos = (key, fallback) => {
  try {
    const p = JSON.parse(localStorage.getItem(key));
    if (p && typeof p.x === "number" && typeof p.y === "number") return p;
  } catch (e) {}
  return fallback;
};
const savePos = (key, p) => { try { localStorage.setItem(key, JSON.stringify(p)); } catch (e) {} };

function useDraggable(storageKey, fallback, ref) {
  const [pos, setPos] = useState(() => readPos(storageKey, fallback()));
  const drag = useRef(null);
  const clamp = (p) => {
    const w = ref.current ? ref.current.offsetWidth : BUBBLE;
    const h = ref.current ? ref.current.offsetHeight : BUBBLE;
    return {
      x: Math.min(Math.max(MARGIN, p.x), Math.max(MARGIN, window.innerWidth - w - MARGIN)),
      y: Math.min(Math.max(MARGIN, p.y), Math.max(MARGIN, window.innerHeight - h - MARGIN)),
    };
  };
  useEffect(() => {
    const onResize = () => setPos((p) => clamp(p));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const handlers = {
    onPointerDown: (e) => {
      if (e.button !== undefined && e.button !== 0) return;
      if (e.target.closest("[data-nodrag]")) return;
      drag.current = { sx: e.clientX, sy: e.clientY, ox: pos.x, oy: pos.y, id: e.pointerId, moved: false };
    },
    onPointerMove: (e) => {
      const d = drag.current;
      if (!d) return;
      const dx = e.clientX - d.sx, dy = e.clientY - d.sy;
      if (!d.moved) {
        if (Math.abs(dx) + Math.abs(dy) < 5) return;
        d.moved = true;
        e.currentTarget.setPointerCapture?.(d.id);
      }
      e.preventDefault();
      setPos(clamp({ x: d.ox + dx, y: d.oy + dy }));
    },
    onPointerUp: (e) => {
      const d = drag.current;
      drag.current = null;
      if (d?.moved) {
        e.currentTarget.releasePointerCapture?.(d.id);
        setPos((p) => { savePos(storageKey, p); return p; });
      }
      return d ? d.moved : false;
    },
    onPointerCancel: () => { drag.current = null; },
  };
  return { pos, setPos, clamp, handlers };
}

export default function LeaveApprovalPopup() {
  const { user, employee } = useAuth();
  const location = useLocation();
  const isDashboard = location.pathname === "/";
  const [pending, setPending] = useState([]);
  const [worked, setWorked] = useState([]);
  const [open, setOpen] = useState(isDashboard);
  const panelRef = useRef(null);
  const bubbleRef = useRef(null);
  const panel = useDraggable("leave_popup_pos", () => ({ x: 20, y: 80 }), panelRef);
  const bubble = useDraggable("leave_bubble_pos", () => ({ x: window.innerWidth - BUBBLE - 24, y: window.innerHeight - BUBBLE - 90 }), bubbleRef);

  const canApprove = user?.role === "admin" || user?.role === "admin_staff";

  const seenLeaves = useRef(null);
  const load = async () => {
    try {
      const { data } = await api.get("/leaves/pending");
      setPending(data);
      const ids = data.map((l) => l.id);
      if (seenLeaves.current && ids.some((id) => !seenLeaves.current.has(id))) {
        new Audio("/ringtone/leave_request.wav").play().catch(() => {});
      }
      seenLeaves.current = new Set([...(seenLeaves.current || []), ...ids]);
    } catch (e) {}
    try {
      const { data } = await api.get("/leaves/came-to-work");
      setWorked(data);
    } catch (e) {}
  };

  useEffect(() => {
    if (!canApprove) return;
    load();
    const int = setInterval(() => !document.hidden && load(), 60000);
    return () => clearInterval(int);
  }, [user]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { setOpen(isDashboard); }, [isDashboard]);

  useEffect(() => {
    if (!pending.length && !worked.length) return;
    panel.setPos((p) => panel.clamp(p));
    bubble.setPos((p) => bubble.clamp(p));
  }, [pending.length, worked.length, open]); // eslint-disable-line react-hooks/exhaustive-deps

  const [reasons, setReasons] = useState({});
  const [pp, setPp] = useState({});
  const postpone = async (l) => {
    const p = pp[l.id] || {};
    if (!p.from) { toast.error("Pick a new date"); return; }
    try {
      await api.put(`/leaves/${l.id}/postpone`, { from_date: p.from, to_date: p.to || p.from, reason: (reasons[l.id] || "").trim() });
      toast.success("Leave postponed");
      setPp((x) => ({ ...x, [l.id]: null })); setReasons((r) => ({ ...r, [l.id]: "" }));
      load();
    } catch (e) { toast.error(e?.response?.data?.detail || "Postpone failed"); }
  };
  const act = async (id, action) => {
    if (action === "reject" && (reasons[id] || "").trim() === "") { toast.error("Please enter a reason for rejecting"); return; }
    try {
      await api.put(`/leaves/${id}/${action}`, { reason: (reasons[id] || "").trim() });
      setReasons((r) => ({ ...r, [id]: "" }));
      toast.success(action === "approve" ? "Leave approved" : "Leave rejected");
      load();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Action failed");
    }
  };

  const ackWorked = async (id) => {
    try { await api.put(`/leaves/${id}/ack-worked`); load(); } catch (e) { toast.error("Action failed"); }
  };
  const total = pending.length + worked.length;

  const [wa, setWa] = useState(null); // { id: leave id, text }
  const sendWhatsApp = (l) => {
    const text = (wa?.text || "").trim();
    if (!text) return;
    let num = String(l.phone || "").replace(/\D/g, "").replace(/^0+/, "");
    if (num.length === 10) num = "91" + num;
    if (num.length < 11 || num.length > 15) { toast.error("No valid phone number for this employee"); return; }
    window.open(`https://wa.me/${num}?text=${encodeURIComponent(text)}`, "_blank", "noopener,noreferrer");
    setWa(null);
  };

  if (!canApprove || total === 0) return null;

  if (!open) {
    return createPortal(
      <div
        ref={bubbleRef}
        role="button"
        aria-label={`Leave requests (${total})`}
        data-testid="leave-bubble"
        {...bubble.handlers}
        onPointerUp={(e) => { if (!bubble.handlers.onPointerUp(e)) setOpen(true); }}
        style={{ left: bubble.pos.x, top: bubble.pos.y, width: BUBBLE, height: BUBBLE, touchAction: "none" }}
        className="fixed z-[9999] rounded-full bg-emerald-600 text-white shadow-xl shadow-emerald-600/30 flex items-center justify-center cursor-grab active:cursor-grabbing select-none hover:bg-emerald-700 transition-colors"
      >
        <CalendarClock className="w-6 h-6 pointer-events-none" />
        <span className="absolute -top-1 -right-1 min-w-[22px] h-[22px] px-1 rounded-full bg-red-500 text-white text-xs font-bold flex items-center justify-center border-2 border-white pointer-events-none">
          {total}
        </span>
      </div>,
      document.body
    );
  }

  return createPortal(
    <div
      ref={panelRef}
      {...panel.handlers}
      className="fixed z-[9999] bg-white rounded-2xl shadow-2xl border border-slate-200 overflow-hidden w-80 max-w-[calc(100vw-16px)] cursor-grab active:cursor-grabbing select-none animate-in fade-in slide-in-from-bottom-4 duration-300"
      style={{ left: panel.pos.x, top: panel.pos.y, touchAction: "none" }}
    >
      <div className="bg-slate-50 border-b border-slate-100 p-2 flex items-center justify-between">
        <div className="flex items-center text-slate-500 gap-1.5 px-1">
          <GripHorizontal className="w-4 h-4" />
          <span className="text-xs font-semibold uppercase tracking-wider">Leave Requests ({total})</span>
        </div>
        <button type="button" data-nodrag aria-label="Minimise" onClick={() => setOpen(false)}
          className="w-7 h-7 rounded-lg flex items-center justify-center text-slate-500 hover:bg-slate-200 hover:text-slate-800">
          <X className="w-4 h-4" />
        </button>
      </div>
      <div className="max-h-96 overflow-y-auto p-3 space-y-3 snap-y snap-mandatory">
        {pending.map((l) => (
          <div key={l.id} className="relative snap-start bg-slate-50 rounded-xl p-3 border border-slate-100">
            <div className="flex items-center gap-2 mb-2">
              <Avatar name={l.employee_name} size={28} />
              <div>
                <p className="text-sm font-semibold text-slate-800 leading-none">{l.employee_name}</p>
                <p className="text-[10px] text-slate-500 mt-1">{l.leave_type}</p>
              </div>
              {l.employee_id !== employee?.id && (
                <button type="button" data-nodrag title="WhatsApp" aria-label={`WhatsApp ${l.employee_name}`} onClick={() => setWa((w) => (w?.id === l.id ? null : { id: l.id, text: "" }))}
                  className="ml-auto shrink-0 w-8 h-8 rounded-lg border border-emerald-200 text-emerald-600 bg-white flex items-center justify-center hover:bg-emerald-50">
                  <MessageCircle className="w-4 h-4" />
                </button>
              )}
            </div>
            {wa?.id === l.id && (
              <div data-nodrag onPointerDown={(e) => e.stopPropagation()} className="absolute right-3 top-12 z-10 w-60 p-2 rounded-xl bg-white border border-slate-200 shadow-xl select-text cursor-auto">
                <div className="flex items-center justify-between mb-1">
                  <span className="text-[11px] font-semibold text-slate-600">WhatsApp message</span>
                  <button type="button" aria-label="Close message box" onClick={() => setWa(null)} className="text-slate-400 hover:text-slate-700">
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
                <textarea autoFocus rows={3} value={wa.text} onChange={(e) => setWa({ id: l.id, text: e.target.value })} placeholder="Type a message" className="w-full text-xs p-2 rounded-lg border border-slate-200 bg-white cursor-text focus:outline-none focus:ring-1 focus:ring-emerald-500 resize-none" />
                <Button size="sm" disabled={!wa.text.trim()} onClick={() => sendWhatsApp(l)} className="w-full mt-1 h-7 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-xs">
                  <Send className="w-3.5 h-3.5 mr-1" /> Send
                </Button>
              </div>
            )}
            <p className="text-xs font-medium text-slate-700 bg-white p-2 rounded-lg border border-slate-200 mb-2 shadow-sm">
              {l.category} {l.category === "Half Day" ? `(${l.half_day_type})` : l.category === "Permission" ? `(${fmtPerm(l)})` : ""}
              <br />
              <span className="text-slate-500 font-normal mt-0.5 inline-block">
                {dateStr(l.from_date)}{l.category === "Full Day" ? ` → ${dateStr(l.to_date)}` : ""}
              </span>
            </p>
            {l.reason && <p className="text-xs text-slate-600 mb-3 italic">"{l.reason}"</p>}
            <textarea data-nodrag rows={2} value={reasons[l.id] || ""} onChange={(e) => setReasons((r) => ({ ...r, [l.id]: e.target.value }))} onPointerDown={(e) => e.stopPropagation()} placeholder="Reason (required to reject)" className="w-full mb-2 text-xs p-2 rounded-lg border border-slate-200 bg-white select-text cursor-text focus:outline-none focus:ring-1 focus:ring-emerald-500 resize-none" />
            <div className="grid grid-cols-3 gap-1.5" data-nodrag>
              <Button size="sm" onClick={() => act(l.id, "approve")} className="w-full min-w-0 px-1 h-8 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-xs">
                <Check className="w-3.5 h-3.5 mr-1" /> Approve
              </Button>
              <Button size="sm" variant="outline" onClick={() => act(l.id, "reject")} className="w-full min-w-0 px-1 h-8 rounded-lg border-red-200 text-red-600 hover:bg-red-50 text-xs">
                <X className="w-3.5 h-3.5 mr-1" /> Reject
              </Button>
              <Button size="sm" variant="outline" onClick={() => setPp((x) => ({ ...x, [l.id]: x[l.id] ? null : { from: "", to: "" } }))} className="w-full min-w-0 px-1 h-8 rounded-lg border-amber-200 text-amber-700 hover:bg-amber-50 text-xs">
                <CalendarClock className="w-3.5 h-3.5 mr-1" /> Postpone
              </Button>
            </div>
            {pp[l.id] && (
              <div data-nodrag onPointerDown={(e) => e.stopPropagation()} className="mt-2 p-2 rounded-lg bg-amber-50 border border-amber-200 space-y-2 select-text">
                <div className="flex gap-2">
                  <label className="flex-1 text-[10px] text-slate-600">New from<input type="date" value={pp[l.id].from} onChange={(e) => setPp((x) => ({ ...x, [l.id]: { ...x[l.id], from: e.target.value } }))} className="mt-0.5 w-full h-7 px-1 text-xs rounded border border-slate-200" /></label>
                  {l.category === "Full Day" && <label className="flex-1 text-[10px] text-slate-600">New to<input type="date" min={pp[l.id].from} value={pp[l.id].to} onChange={(e) => setPp((x) => ({ ...x, [l.id]: { ...x[l.id], to: e.target.value } }))} className="mt-0.5 w-full h-7 px-1 text-xs rounded border border-slate-200" /></label>}
                </div>
                <Button size="sm" onClick={() => postpone(l)} className="w-full h-7 rounded-lg bg-amber-600 hover:bg-amber-700 text-xs">Confirm postpone</Button>
              </div>
            )}
          </div>
        ))}
        {worked.map((l) => (
          <div key={`w-${l.id}`} className="snap-start bg-amber-50 rounded-xl p-3 border border-amber-200">
            <div className="flex items-center gap-2 mb-2">
              <Avatar name={l.employee_name} size={28} />
              <div>
                <p className="text-sm font-semibold text-slate-800 leading-none">{l.employee_name}</p>
                <p className="text-[10px] text-amber-700 mt-1">Came to work on leave day</p>
              </div>
            </div>
            <p className="text-xs font-medium text-slate-700 bg-white p-2 rounded-lg border border-amber-200 mb-2 shadow-sm">
              {l.leave_type} · {l.status === "Cancelled" ? "Leave cancelled" : `Reduced to ${l.days} day(s)`}
              <br />
              <span className="text-slate-500 font-normal mt-0.5 inline-block">
                Worked on: {(l.worked_dates || []).map(dateStr).join(", ")}
              </span>
            </p>
            <div className="flex gap-2" data-nodrag>
              <Button size="sm" onClick={() => ackWorked(l.id)} className="flex-1 h-8 rounded-lg bg-amber-500 hover:bg-amber-600 text-xs">
                <Check className="w-3.5 h-3.5 mr-1" /> OK
              </Button>
            </div>
          </div>
        ))}
      </div>
    </div>,
    document.body
  );
}

function fmtPerm(l) { const h = +l.permission_hours || 0; const m = +l.permission_minutes || 0; return ((h ? h + "h" : "") + (m ? (h ? " " : "") + m + "m" : "")) || "0h"; }
