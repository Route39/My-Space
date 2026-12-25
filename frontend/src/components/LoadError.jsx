import { Button } from "@/components/ui/button";

export default function LoadError({ onRetry }) {
  return (
    <div className="rounded-2xl bg-white border border-slate-200 p-8 text-center">
      <p className="font-semibold text-slate-800">Could not load this page</p>
      <p className="text-sm text-slate-500 mt-1 mb-4">Check your internet connection and try again.</p>
      <Button onClick={onRetry} className="rounded-xl bg-emerald-600 hover:bg-emerald-700">Retry</Button>
    </div>
  );
}
