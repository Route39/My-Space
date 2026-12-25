import { useEffect, useState } from "react";

let ask = null;

// In-app replacement for window.confirm: if (!(await confirmBox("Delete?"))) return;
export const confirmBox = (msg) =>
  new Promise((res) => { if (ask) ask({ msg, res }); else res(window.confirm(msg)); });

export function ConfirmHost() {
  const [q, setQ] = useState(null);
  useEffect(() => {
    ask = (next) => setQ((old) => { old?.res(false); return next; });
    return () => { ask = null; };
  }, []);
  if (!q) return null;
  const close = (v) => { q.res(v); setQ(null); };
  return (
    <div className="fixed inset-0 z-[400] flex items-center justify-center bg-black/50 p-4" style={{ pointerEvents: "auto" }}>
      <div role="alertdialog" aria-modal="true" className="bg-white rounded-2xl p-6 w-full max-w-sm shadow-2xl">
        <h3 className="font-heading font-semibold text-slate-900 text-lg">Please confirm</h3>
        <p className="text-sm text-slate-600 mt-2">{q.msg}</p>
        <div className="flex justify-end gap-2 mt-5">
          <button type="button" autoFocus onClick={() => close(false)} className="px-4 h-10 rounded-xl border border-slate-200 text-sm font-medium text-slate-700">Cancel</button>
          <button type="button" onClick={() => close(true)} className="px-4 h-10 rounded-xl bg-red-600 hover:bg-red-700 text-sm font-medium text-white">Yes</button>
        </div>
      </div>
    </div>
  );
}
