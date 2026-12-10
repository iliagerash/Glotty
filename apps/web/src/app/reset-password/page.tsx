"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Button, Field, Notice, Page, PASSWORD_MIN, TextLink, useAction } from "@/components/ui";
import { glotty } from "@/lib/glotty";

function ResetForm() {
  const token = useSearchParams().get("token") ?? "";
  const { busy, error, run } = useAction();
  const [done, setDone] = useState(false);

  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const password = String(new FormData(e.currentTarget).get("password"));
    run(async () => {
      await glotty.resetPassword(token, password);
      setDone(true);
    });
  }

  if (done) {
    return (
      <Notice kind="info">
        Your password is changed and every device is signed out. <TextLink href="/sign-in">Sign in</TextLink> with the new one.
      </Notice>
    );
  }
  return (
    <form onSubmit={submit} className="space-y-4">
      <Field label={`New password (at least ${PASSWORD_MIN} characters)`} name="password" type="password" autoComplete="new-password" minLength={PASSWORD_MIN} />
      {error && <Notice kind="error">{error}</Notice>}
      <Button busy={busy} disabled={!token}>
        Set the new password
      </Button>
    </form>
  );
}

export default function ResetPassword() {
  return (
    <Page title="Choose a new password">
      <Suspense>
        <ResetForm />
      </Suspense>
    </Page>
  );
}
