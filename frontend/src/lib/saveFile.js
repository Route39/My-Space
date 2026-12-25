import { Capacitor } from "@capacitor/core";
import { Filesystem, Directory } from "@capacitor/filesystem";
import { Share } from "@capacitor/share";
import { toast } from "sonner";

const toDataUrl = (blob) =>
  new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(r.result);
    r.onerror = () => rej(r.error);
    r.readAsDataURL(blob);
  });

// file: a Blob or a data URL. Browser: normal download. Mobile app: opens the Save/Share screen.
// Returns true when the file was handed over.
export async function saveFile(file, name) {
  if (Capacitor.isNativePlatform()) {
    if (!Capacitor.isPluginAvailable("Filesystem") || !Capacitor.isPluginAvailable("Share")) {
      toast.error("Please update the My Space app to save files.");
      return false;
    }
    const dataUrl = typeof file === "string" ? file : await toDataUrl(file);
    const { uri } = await Filesystem.writeFile({
      path: name.replace(/[^\w.\- ]+/g, "_"),
      data: dataUrl.slice(dataUrl.indexOf(",") + 1),
      directory: Directory.Cache,
    });
    try {
      await Share.share({ title: name, files: [uri] });
    } catch (e) {
      if (/cancel/i.test(e?.message || "")) return false;
      throw e;
    }
    return true;
  }
  const url = typeof file === "string" ? file : URL.createObjectURL(file);
  const a = document.createElement("a");
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  if (typeof file !== "string") setTimeout(() => URL.revokeObjectURL(url), 2000);
  return true;
}
