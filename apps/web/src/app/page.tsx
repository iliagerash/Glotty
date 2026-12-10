"use client";

import { TextLink } from "@/components/ui";
import { useSession } from "@/components/session";

/**
 * The learner experience is being rebuilt on a measured evaluator (§49). For
 * now: accounts, practice items with the instant check, and the detector to try by hand.
 */
export default function Home() {
  const { user } = useSession();
  return (
    <main className="mx-auto max-w-xl px-4 py-16">
      <h1 className="text-3xl font-semibold">Glotty</h1>
      <p className="mt-3 text-slate-700">
        The conversation is being rebuilt on top of a measured evaluator. Nothing is open to learners yet.
      </p>
      <p className="mt-6 text-slate-700">
        {user ? (
          <>
            <TextLink href="/practice">Practice</TextLink> with checked items, or try the{" "}
            <TextLink href="/try">error detector</TextLink> on a sentence of your own.
          </>
        ) : (
          <>
            <TextLink href="/sign-in">Sign in</TextLink> or <TextLink href="/sign-up">create an account</TextLink> to practise
            and to try the error detector.
          </>
        )}
      </p>
    </main>
  );
}
