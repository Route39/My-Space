import { Link } from "react-router-dom";

export default function LegalLinks() {
  return (
    <div className="mt-6 flex flex-wrap justify-center gap-x-4 gap-y-2 text-xs text-slate-400">
      <Link to="/privacy-policy" className="hover:text-slate-600">Privacy Policy</Link>
      <Link to="/terms-and-conditions" className="hover:text-slate-600">Terms &amp; Conditions</Link>
      <Link to="/delete-account" className="hover:text-slate-600">Delete account</Link>
    </div>
  );
}