import PayslipEdit from "@/pages/PayslipEdit";
import { useEffect, useState } from "react";
import { FileText } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import LoadError from "@/components/LoadError";
import { StatusBadge } from "@/components/common";
import { EmptyState } from "@/components/ui-bits";
import { money } from "@/lib/format";

export default function Payslip() {
  const [slips, setSlips] = useState([]);
  const [active, setActive] = useState(null);

  const [loadErr, setLoadErr] = useState(false);
  const firstLoad = () => {
    setLoadErr(false);
    api.get("/payroll/me").then((r) => { setSlips(r.data); if (r.data.length) openSlip(r.data[0].id); }).catch(() => setLoadErr(true));
  };
  useEffect(() => { firstLoad(); }, []);

  const openSlip = async (id) => {
    try { const { data } = await api.get(`/payslip/${id}`); setActive(data); }
    catch (e) { toast.error("Could not load. Check your internet and try again."); }
  };

  if (loadErr) return <LoadError onRetry={firstLoad} />;
  if (slips.length === 0)
    return (
      <div className="space-y-6">
        <div className="rounded-2xl bg-white border border-slate-200"><EmptyState icon={FileText} title="No payslips available yet" subtitle="Your payslip appears here once payroll is approved." /></div>
      </div>
    );

  return (
    <div className="grid lg:grid-cols-4 gap-6">
      <div className="lg:col-span-1 min-w-0">
        <p className="text-xs font-medium text-slate-400 uppercase tracking-wide mb-2">Payslips</p>
        <div className="flex lg:flex-col gap-2 overflow-x-auto lg:overflow-visible pb-2 lg:pb-0 no-scrollbar">
        {slips.map((s) => (
          <button key={s.id} onClick={() => openSlip(s.id)} data-testid={`slip-${s.month}`}
            className={`w-40 shrink-0 lg:w-full text-left rounded-xl border p-3 transition-colors ${active?.payroll?.id === s.id ? "border-emerald-300 bg-emerald-50/60" : "border-slate-200 bg-white hover:border-slate-300"}`}>
            <div className="flex items-center justify-between"><p className="font-medium text-slate-800">{new Date(s.month + "-01").toLocaleDateString("en-IN", { timeZone: "UTC", month: "short", year: "numeric" })}</p><StatusBadge status={s.status} /></div>
            <p className="text-xs text-slate-400 mt-1">Net {money(s.net)}</p>
          </button>
        ))}
        </div>
      </div>

      {active && <div className="lg:col-span-3 min-w-0"><PayslipEdit readOnly pid={active.payroll.id} /></div>}
    </div>
  );
}
