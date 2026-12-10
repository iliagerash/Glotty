"use client";

import { useRouter } from "next/navigation";
import { Button, Field, Notice, Page, TextLink, useAction } from "@/components/ui";
import { useSession } from "@/components/session";
import { glotty } from "@/lib/glotty";

export default function SignIn() {
  const { setUser } = useSession();
  const router = useRouter();
  const { busy, error, run } = useAction();

  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    run(async () => {
      setUser(await glotty.signIn(String(form.get("email")), String(form.get("password"))));
      router.push("/");
    });
  }

  return (
    <Page title="Sign in">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Email" name="email" type="email" autoComplete="email" />
        <Field label="Password" name="password" type="password" autoComplete="current-password" />
        {error && <Notice kind="error">{error}</Notice>}
        <Button busy={busy}>Sign in</Button>
      </form>
      <p className="text-sm text-slate-600">
        <TextLink href="/forgot-password">Forgot your password?</TextLink> · No account?{" "}
        <TextLink href="/sign-up">Create one</TextLink>
      </p>
    </Page>
  );
}
