"use client";

import type { Detection } from "@glotty/api";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, Notice, useAction } from "@/components/ui";
import { useSession } from "@/components/session";
import { glotty } from "@/lib/glotty";

const CONCEPTS = [
  { key: "pret_imp", name: "Preterite vs imperfect" },
  { key: "por_para", name: "Por vs para" },
];

/**
 * The native-LM detector by hand: every target form, its counterpart, and how
 * much each model prefers the counterpart (in nats). A form is flagged only
 * when every model of the concept's rule passes its threshold.
 */
export default function TryDetector() {
  const { user } = useSession();
  const router = useRouter();
  const { busy, error, run } = useAction();
  const [result, setResult] = useState<Detection | null>(null);

  useEffect(() => {
    if (user === null) router.replace("/sign-in");
  }, [user, router]);
  if (!user) return null;

  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    run(async () => {
      setResult(null);
      setResult(await glotty.detect(String(form.get("response")), String(form.get("concept"))));
    });
  }

  return (
    <main className="mx-auto w-full max-w-2xl px-4 py-12">
      <h1 className="text-2xl font-semibold">Error detector</h1>
      <p className="mt-2 text-sm text-slate-600">
        Write a few sentences in Spanish. The first request after the API starts loads the models and takes a minute or two; after that, a few seconds.
      </p>
      <form onSubmit={submit} className="mt-6 space-y-4">
        <textarea
          name="response"
          required
          maxLength={2000}
          rows={4}
          className="block w-full rounded-md border border-slate-300 bg-white px-3 py-2 shadow-sm focus:border-slate-500 focus:outline-none"
          defaultValue="Cuando era niño, todos los veranos fui a la playa con mi familia."
        />
        <select name="concept" className="block w-full rounded-md border border-slate-300 bg-white px-3 py-2">
          {CONCEPTS.map((c) => (
            <option key={c.key} value={c.key}>
              {c.name}
            </option>
          ))}
        </select>
        {error && <Notice kind="error">{error}</Notice>}
        <Button busy={busy}>Check</Button>
      </form>

      {result && (
        <section className="mt-8 space-y-3">
          <p className="font-medium">
            {result.evaluation === "incorrect"
              ? `Probable error: “${result.flag?.form}” → “${result.flag?.alternative}”`
              : result.evaluation === "correct"
                ? "No error found."
                : result.evaluation === "not_applicable"
                  ? "No form of this concept in the text."
                  : "Forms found, but none could be judged."}
          </p>
          {result.forms.length > 0 && (
            <table className="w-full text-left text-sm">
              <thead className="text-slate-500">
                <tr>
                  <th className="py-1">Form</th>
                  <th>Counterpart</th>
                  {result.models.map((m) => (
                    <th key={m}>{m.replace(/^(causal|mlm)_/, "").replace(/_/g, " ")}</th>
                  ))}
                  <th>Flagged</th>
                </tr>
              </thead>
              <tbody>
                {result.forms.map((f) => (
                  <tr key={f.index} className={f.flagged ? "font-medium text-red-700" : ""}>
                    <td className="py-1">{f.form}</td>
                    <td>{f.alternative}</td>
                    {result.models.map((m) => (
                      <td key={m}>{f.margins[m]?.toFixed(2)}</td>
                    ))}
                    <td>{f.flagged ? "yes" : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className="text-xs text-slate-500">Rule {result.rule_version}. Margins in nats: positive means the model prefers the counterpart.</p>
        </section>
      )}
    </main>
  );
}
