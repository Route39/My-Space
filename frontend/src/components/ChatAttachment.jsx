import { useEffect, useState } from "react";
import { toast } from "sonner";
import api from "@/lib/api";
import { saveFile } from "@/lib/saveFile";

export default function ChatAttachment({ msg }) {
  const [src, setSrc] = useState(null);
  const path = msg.attachment_url.replace(/^\/api/, "");
  const image = msg.attachment_type === "image";
  const load = async () => (await api.get(path, { responseType: "blob" })).data;
  useEffect(() => {
    if (!image) return;
    let url, off;
    load().then((b) => { if (!off) setSrc((url = URL.createObjectURL(b))); }).catch(() => {});
    return () => { off = true; if (url) URL.revokeObjectURL(url); };
  }, [path]); // eslint-disable-line
  const save = async () => {
    try { await saveFile(await load(), msg.attachment_name || "file"); }
    catch { toast.error("Could not open file"); }
  };
  return (
    <button type="button" onClick={save} className="block mb-1 text-sm underline">
      {src ? <img src={src} alt={msg.attachment_name} className="max-w-[240px] max-h-[240px] rounded-lg object-cover" /> : msg.attachment_name}
    </button>
  );
}
