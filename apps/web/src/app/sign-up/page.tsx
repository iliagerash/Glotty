"use client";

import { useRouter } from "next/navigation";
import { Button, Field, Notice, Page, PASSWORD_MIN, TextLink, useAction } from "@/components/ui";
import { useSession } from "@/components/session";
import { glotty } from "@/lib/glotty";

export default function SignUp() {
  const { setUser } = useSession();
  const router = useRouter();
  const { busy, error, run } = useAction();

  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    run(async () => {
      const name = String(form.get("name") || "") || undefined;
      setUser(await glotty.signUp(String(form.get("email")), String(form.get("password")), name));
      router.push("/account");
    });
  }

  return (
    <Page title="Create an account">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Name (optional)" name="name" autoComplete="name" required={false} />
        <Field label="Email" name="email" type="email" autoComplete="email" />
        <Field label={`Password (at least ${PASSWORD_MIN} characters)`} name="password" type="password" autoComplete="new-password" minLength={PASSWORD_MIN} />
        {error && <Notice kind="error">{error}</Notice>}
        <Button busy={busy}>Create account</Button>
      </form>
      <p className="text-sm text-slate-600">
        Already have one? <TextLink href="/sign-in">Sign in</TextLink>
      </p>
    </Page>
  );
}
