import { useState } from "react";
import { api, ApiError, auth } from "../api";

export function AuthPage({ onDone }: { onDone: () => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const { access_token } = await (mode === "login" ? api.login : api.register)(email, password);
      auth.set(access_token);
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not reach the server.");
    } finally { setBusy(false); }
  }

  return (
    <main className="mx-auto grid min-h-full max-w-5xl items-center gap-12 px-6 py-12 md:grid-cols-[1.1fr_1fr]">
      <section>
        <Logo />
        <h1 className="mt-8 text-4xl font-bold md:text-5xl">Every fix is a line in the ledger.</h1>
        <p className="mt-4 max-w-[34rem] text-lg text-[var(--color-muted)]">
          Upload a messy CSV or Excel file. See each duplicate, odd date and misspelling as a proposed change.
          Accept it, reject it, or undo it later. Your original file never changes.
        </p>
        <div className="mt-8 max-w-[34rem] rounded-[3px] border border-[var(--color-rule-strong)] bg-white p-4 text-sm">
          <div className="cell mb-2 text-[var(--color-muted)]">Order date, row 14</div>
          <div className="cell"><span className="del">03/04/2024</span> <span aria-hidden>→</span> <span className="ins">2024-03-04</span></div>
          <div className="mt-3 flex items-center gap-2 text-[var(--color-muted)]"><span className="tag tag-pending">to review</span>read as DD/MM/YYYY, because another row in this column is 15/03/2024</div>
        </div>
      </section>
      <form onSubmit={submit} className="rule-t pt-6 md:border-t-0 md:border-l md:border-[var(--color-rule)] md:pl-10" aria-label={mode === "login" ? "Sign in" : "Create account"}>
        <h2 className="text-2xl font-semibold">{mode === "login" ? "Sign in" : "Create your account"}</h2>
        <label className="mt-5 block text-sm font-semibold" htmlFor="email">Email</label>
        <input id="email" className="field mt-1" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        <label className="mt-4 block text-sm font-semibold" htmlFor="password">Password</label>
        <input id="password" className="field mt-1" type="password" required minLength={10} maxLength={128}
          autoComplete={mode === "login" ? "current-password" : "new-password"} value={password} onChange={(e) => setPassword(e.target.value)} />
        {mode === "register" && <p className="mt-1 text-sm text-[var(--color-muted)]">Use at least 10 characters.</p>}
        {error && <p role="alert" className="mt-3 text-[var(--color-rejected)]">{error}</p>}
        <button className="btn mt-5 w-full justify-center py-2" disabled={busy} type="submit">{mode === "login" ? "Sign in" : "Create account"}</button>
        <button type="button" className="mt-3 text-sm underline underline-offset-2" onClick={() => { setMode(mode === "login" ? "register" : "login"); setError(null); }}>
          {mode === "login" ? "Need an account? Create one" : "Have an account? Sign in"}
        </button>
      </form>
    </main>
  );
}

export function Logo() {
  return (
    <div className="flex items-center gap-2.5">
      <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden><rect width="32" height="32" rx="5" fill="#16202B" /><rect x="6" y="9" width="12" height="4" fill="#F4D35E" /><rect x="6" y="15" width="20" height="4" fill="#1E7A52" /><rect x="6" y="21" width="8" height="4" fill="#B5382F" /></svg>
      <span className="font-display text-xl font-bold">TheDataBreakdown</span>
    </div>
  );
}
