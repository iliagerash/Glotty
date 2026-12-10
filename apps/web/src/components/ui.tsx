"use client";

import { ApiError } from "@glotty/api";
import Link from "next/link";
import { useState } from "react";

export function Page({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="mx-auto w-full max-w-md px-4 py-12">
      <h1 className="text-2xl font-semibold">{title}</h1>
      <div className="mt-6 space-y-4">{children}</div>
    </main>
  );
}

export function Field(props: { label: string; name: string; type?: string; autoComplete?: string; required?: boolean; minLength?: number }) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-slate-700">{props.label}</span>
      <input
        className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-3 py-2 shadow-sm focus:border-slate-500 focus:outline-none"
        name={props.name}
        type={props.type ?? "text"}
        autoComplete={props.autoComplete}
        required={props.required ?? true}
        minLength={props.minLength}
      />
    </label>
  );
}

export function Button({ children, busy, ...rest }: React.ButtonHTMLAttributes<HTMLButtonElement> & { busy?: boolean }) {
  return (
    <button
      {...rest}
      disabled={busy || rest.disabled}
      className="w-full rounded-md bg-slate-900 px-4 py-2 font-medium text-white hover:bg-slate-700 disabled:opacity-50"
    >
      {busy ? "…" : children}
    </button>
  );
}

export function Notice({ kind, children }: { kind: "error" | "info"; children: React.ReactNode }) {
  const style = kind === "error" ? "border-red-200 bg-red-50 text-red-800" : "border-slate-200 bg-white text-slate-700";
  return <p className={`rounded-md border px-3 py-2 text-sm ${style}`}>{children}</p>;
}

export function TextLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <Link href={href} className="text-slate-900 underline underline-offset-2 hover:text-slate-600">
      {children}
    </Link>
  );
}

/** A form's submit state: runs the action, shows its error. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Is the API running?");
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, run };
}

export const PASSWORD_MIN = 10;
