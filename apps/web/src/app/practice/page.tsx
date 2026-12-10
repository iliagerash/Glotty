"use client";

import type { AnswerResult, ItemFormat, PracticeItem } from "@glotty/api";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, Notice, useAction } from "@/components/ui";
import { useSession } from "@/components/session";
import { glotty } from "@/lib/glotty";

const CONCEPTS = [
  { key: "pret_imp", name: "Preterite vs imperfect", instruction: "Put the verb in the preterite or the imperfect." },
  { key: "por_para", name: "Por vs para", instruction: "Complete with por or para." },
];

/**
 * Practice items with the synchronous verdict: the answer is checked against
 * the key stored with the item, with no model call. Answers are not recorded
 * yet (that needs sessions, step 4).
 */
export default function Practice() {
  const { user } = useSession();
  const router = useRouter();
  const { busy, error, run } = useAction();
  const [concept, setConcept] = useState(CONCEPTS[0].key);
  const [format, setFormat] = useState<ItemFormat>("choice");
  const [items, setItems] = useState<PracticeItem[] | null>(null);
  const [index, setIndex] = useState(0);
  const [result, setResult] = useState<AnswerResult | null>(null);
  const [tally, setTally] = useState({ correct: 0, answered: 0 });

  useEffect(() => {
    if (user === null) router.replace("/sign-in");
  }, [user, router]);
  if (!user) return null;

  const spec = CONCEPTS.find((c) => c.key === concept)!;
  const item = items?.[index];
  const formatHere: ItemFormat = item && item.formats.includes(format) ? format : "choice";

  function start() {
    run(async () => {
      setItems(await glotty.items(concept, 10));
      setIndex(0);
      setResult(null);
      setTally({ correct: 0, answered: 0 });
    });
  }

  function submit(response: string) {
    if (!item) return;
    run(async () => {
      const r = await glotty.answer(item.id, formatHere, response);
      setResult(r);
      setTally((t) => ({ correct: t.correct + (r.evaluation === "correct" ? 1 : 0), answered: t.answered + 1 }));
    });
  }

  function onCloze(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    submit(String(new FormData(e.currentTarget).get("response")));
  }

  const [before, after] = item ? item.sentence.split("___") : ["", ""];

  return (
    <main className="mx-auto w-full max-w-2xl px-4 py-12">
      <h1 className="text-2xl font-semibold">Practice</h1>
      <div className="mt-6 flex flex-wrap gap-3">
        <select
          value={concept}
          onChange={(e) => {
            setConcept(e.target.value);
            setItems(null);
          }}
          className="rounded-md border border-slate-300 bg-white px-3 py-2"
        >
          {CONCEPTS.map((c) => (
            <option key={c.key} value={c.key}>
              {c.name}
            </option>
          ))}
        </select>
        <select
          value={format}
          onChange={(e) => setFormat(e.target.value as ItemFormat)}
          className="rounded-md border border-slate-300 bg-white px-3 py-2"
        >
          <option value="choice">Choose</option>
          <option value="cloze">Type (verbs only)</option>
        </select>
        <div className="w-32">
          <Button busy={busy && !items} onClick={start}>
            {items ? "Restart" : "Start"}
          </Button>
        </div>
      </div>
      {error && (
        <div className="mt-4">
          <Notice kind="error">{error}</Notice>
        </div>
      )}
      {items && items.length === 0 && (
        <div className="mt-6">
          <Notice kind="info">No items for this concept yet. Generate them, then run `glotty db seed`.</Notice>
        </div>
      )}

      {item && (
        <section className="mt-8 space-y-5">
          <p className="text-sm text-slate-500">
            {index + 1} of {items!.length} · {spec.instruction}
          </p>
          <p className="text-lg leading-relaxed">
            {item.context && <span>{item.context} </span>}
            <span>
              {before}
              <span className="inline-block min-w-16 border-b-2 border-slate-400 text-center font-medium">
                {result ? result.answers[0] : formatHere === "cloze" && item.lemma ? `(${item.lemma})` : " "}
              </span>
              {after}
            </span>
          </p>

          {!result &&
            (formatHere === "choice" ? (
              <div className="flex gap-3">
                {item.options.map((o) => (
                  <button
                    key={o}
                    disabled={busy}
                    onClick={() => submit(o)}
                    className="rounded-md border border-slate-300 bg-white px-4 py-2 font-medium hover:border-slate-500 disabled:opacity-50"
                  >
                    {o}
                  </button>
                ))}
              </div>
            ) : (
              <form onSubmit={onCloze} className="flex gap-3">
                <input
                  name="response"
                  autoFocus
                  autoComplete="off"
                  required
                  className="block w-48 rounded-md border border-slate-300 bg-white px-3 py-2 shadow-sm focus:border-slate-500 focus:outline-none"
                />
                <div className="w-32">
                  <Button busy={busy}>Check</Button>
                </div>
              </form>
            ))}

          {result && (
            <div className="space-y-3">
              <Notice kind={result.evaluation === "incorrect" ? "error" : "info"}>
                {result.evaluation === "correct"
                  ? "Correct."
                  : result.evaluation === "incorrect"
                    ? `Not here: the answer is “${result.answers[0]}” (${result.diagnosis_code}).`
                    : `I can't check that answer instantly. The expected form is “${result.answers[0]}”.`}
                {result.note && ` ${result.note}`}
              </Notice>
              {index + 1 < items!.length ? (
                <div className="w-32">
                  <Button
                    onClick={() => {
                      setIndex(index + 1);
                      setResult(null);
                    }}
                  >
                    Next
                  </Button>
                </div>
              ) : (
                <p className="text-sm text-slate-600">
                  Done: {tally.correct} of {tally.answered} correct.
                </p>
              )}
            </div>
          )}
          <p className="text-xs text-slate-500">Checked against the item's stored key ({result?.evaluator_version ?? "key/v1"}), no model call.</p>
        </section>
      )}
    </main>
  );
}
