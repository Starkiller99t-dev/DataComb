import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, auth, setUnauthorizedHandler } from "./api";
import { fmtBytes } from "./format";
import { AuthPage, Logo } from "./pages/AuthPage";
import { DatasetView } from "./pages/DatasetView";
import type { Dataset } from "./types";

export default function App() {
  const [signedIn, setSignedIn] = useState(!!auth.token);
  const [email, setEmail] = useState("");
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => { setUnauthorizedHandler(() => setSignedIn(false)); }, []);
  const refresh = useCallback(async () => {
    try { setDatasets(await api.datasets()); } catch { /* handled by the 401 hook */ }
  }, []);
  useEffect(() => {
    if (!signedIn) return;
    void refresh();
    api.me().then((m) => setEmail(m.email)).catch(() => {});
  }, [signedIn, refresh]);

  async function upload(file: File | undefined) {
    if (!file) return;
    setUploading(true); setUploadError(null);
    try { const ds = await api.upload(file); await refresh(); setSelected(ds.id); }
    catch (e) { setUploadError(e instanceof ApiError ? e.message : "Upload failed."); }
    finally { setUploading(false); if (fileRef.current) fileRef.current.value = ""; }
  }

  if (!signedIn) return <AuthPage onDone={() => setSignedIn(true)} />;
  return (
    <div className="grid min-h-full grid-cols-1 md:grid-cols-[17rem_minmax(0,1fr)]">
      <aside className="border-b border-[var(--color-rule)] bg-[#e9eee9] p-4 md:border-b-0 md:border-r" aria-label="Your datasets">
        <Logo />
        <div className="mt-6">
          <input ref={fileRef} id="file" type="file" accept=".csv,.xlsx" className="sr-only" onChange={(e) => upload(e.target.files?.[0])} />
          <label htmlFor="file" className={`btn w-full cursor-pointer justify-center ${uploading ? "opacity-50" : ""}`}>{uploading ? "Uploading..." : "Upload CSV or Excel"}</label>
          <p className="mt-1 text-xs text-[var(--color-muted)]">Files up to 25 MB. Only .csv and .xlsx are accepted.</p>
          {uploadError && <p role="alert" className="mt-2 text-sm text-[var(--color-rejected)]">{uploadError}</p>}
        </div>
        <nav className="mt-6" aria-label="Datasets">
          <ul>
            {datasets.map((d) => (
              <li key={d.id}>
                <button onClick={() => setSelected(d.id)} aria-current={selected === d.id}
                  className={`w-full rule-b px-2 py-2 text-left ${selected === d.id ? "bg-[var(--color-pending-tint)] shadow-[inset_3px_0_0_var(--color-ink)]" : "hover:bg-[#dde4dd]"}`}>
                  <div className="truncate font-semibold">{d.name}</div>
                  <div className="text-xs text-[var(--color-muted)]">{d.status === "ready" ? `${d.n_rows?.toLocaleString()} rows` : d.status === "failed" ? "Could not process" : "Processing..."}, {fmtBytes(d.size_bytes)}</div>
                </button>
              </li>
            ))}
          </ul>
          {datasets.length === 0 && <p className="text-sm text-[var(--color-muted)]">No datasets yet. Upload a file to see what is wrong with it.</p>}
        </nav>
        <div className="mt-8 text-sm">
          <div className="truncate text-[var(--color-muted)]">{email}</div>
          <button className="underline underline-offset-2" onClick={() => { auth.set(null); setSignedIn(false); setSelected(null); setDatasets([]); }}>Sign out</button>
        </div>
      </aside>
      <main className="min-w-0 p-6 md:p-8">
        {selected ? (
          <DatasetView key={selected} id={selected} onChanged={refresh} onDeleted={() => { setSelected(null); void refresh(); }} />
        ) : (
          <div className="max-w-xl pt-12">
            <h1 className="text-3xl font-bold">Start with a messy file</h1>
            <p className="mt-2 text-[var(--color-muted)]">Upload a CSV or Excel file. You will get a report of what is wrong with it, a list of proposed fixes to accept or reject, and an analyst you can question once it is clean.</p>
          </div>
        )}
      </main>
    </div>
  );
}
