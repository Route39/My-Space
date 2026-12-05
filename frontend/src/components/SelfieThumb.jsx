import { useState } from "react";
import { createPortal } from "react-dom";
import { Camera, X } from "lucide-react";
import api from "@/lib/api";

export default function SelfieThumb({ id, label = "Check-in" }) {
  const [img, setImg] = useState(null);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);

  const show = async (e) => {
    e.stopPropagation();
    setOpen(true);
    if (img) return;
    setLoading(true);
    try {
      const { data } = await api.get(`/attendance/selfie/${id}`);
      setImg(data.image);
    } catch (_) {
      setImg("");
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <button onClick={show} title={`View ${label.toLowerCase()} selfie`}
        className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-700 bg-emerald-50 hover:bg-emerald-100 rounded-md px-1.5 py-0.5">
        <Camera className="w-3 h-3" /> Selfie
      </button>
      {open && createPortal(
        <div className="fixed inset-0 z-[100] bg-black/80 flex items-center justify-center p-4" onClick={() => setOpen(false)}>
          <div className="relative max-w-lg w-full" onClick={(e) => e.stopPropagation()}>
            <button onClick={() => setOpen(false)} className="absolute -top-10 right-0 text-white p-2"><X className="w-5 h-5" /></button>
            {loading ? <p className="text-white text-center">Loading…</p>
              : img ? <img src={img} alt={`${label} selfie`} className="w-full rounded-2xl" />
              : <p className="text-white text-center">Photo not available</p>}
          </div>
        </div>,
        document.body
      )}
    </>
  );
}
