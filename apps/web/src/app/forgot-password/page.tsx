"use client";

import { useState } from "react";
import { Button, Field, Notice, Page, useAction } from "@/components/ui";
import { glotty } from "@/lib/glotty";

export default function ForgotPassword() {
  const { busy, error, run } = useAction();
  const [sent, setSent] = useState(false);

  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const email = String(new FormData(e.currentTarget).get("email"));
    run(async () => {
      await glotty.forgotPassword(email);
      setSent(true);
    });
  }

  return (
    <Page title="Reset your password">
      {sent ? (
        <Notice kind="info">If an account uses that email, a link to reset the password is on its way. It works once, for an hour.</Notice>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <Field label="Email" name="email" type="email" autoComplete="email" />
          {error && <Notice kind="error">{error}</Notice>}
          <Button busy={busy}>Send the link</Button>
        </form>
      )}
    </Page>
  );
}
