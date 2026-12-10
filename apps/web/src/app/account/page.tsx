"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, Field, Notice, Page, PASSWORD_MIN, useAction } from "@/components/ui";
import { useSession } from "@/components/session";
import { glotty } from "@/lib/glotty";

export default function Account() {
  const { user, setUser } = useSession();
  const router = useRouter();
  const signOut = useAction();
  const resend = useAction();
  const change = useAction();
  const remove = useAction();
  const [resent, setResent] = useState(false);

  useEffect(() => {
    if (user === null) router.replace("/sign-in");
  }, [user, router]);
  if (!user) return null;

  function changePassword(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    change.run(async () => {
      await glotty.changePassword(String(form.get("current") ?? ""), String(form.get("new")));
      setUser(null);
      router.push("/sign-in");
    });
  }

  function deleteAccount(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const password = String(new FormData(e.currentTarget).get("password") ?? "") || undefined;
    if (!window.confirm("Delete your account and everything you have written in Glotty? This can't be undone.")) return;
    remove.run(async () => {
      await glotty.deleteAccount(password);
      setUser(null);
      router.push("/");
    });
  }

  return (
    <Page title="Your account">
      <p className="text-slate-700">
        {user.name ? `${user.name}, ` : ""}
        {user.email}
      </p>
      {!user.email_verified && (
        <Notice kind="info">
          Your email isn&apos;t confirmed yet.{" "}
          {resent ? (
            "A new link is on its way."
          ) : (
            <button className="underline" disabled={resend.busy} onClick={() => resend.run(async () => { await glotty.resendVerification(); setResent(true); })}>
              Send the link again
            </button>
          )}
        </Notice>
      )}
      {resend.error && <Notice kind="error">{resend.error}</Notice>}

      <Button busy={signOut.busy} onClick={() => signOut.run(async () => { await glotty.signOut(); setUser(null); router.push("/"); })}>
        Sign out
      </Button>

      <form onSubmit={changePassword} className="space-y-4 border-t border-slate-200 pt-6">
        <h2 className="font-semibold">Change your password</h2>
        {user.has_password && <Field label="Current password" name="current" type="password" autoComplete="current-password" />}
        <Field label={`New password (at least ${PASSWORD_MIN} characters)`} name="new" type="password" autoComplete="new-password" minLength={PASSWORD_MIN} />
        {change.error && <Notice kind="error">{change.error}</Notice>}
        <p className="text-sm text-slate-600">Every device is signed out, this one too.</p>
        <Button busy={change.busy}>Change password</Button>
      </form>

      <form onSubmit={deleteAccount} className="space-y-4 border-t border-slate-200 pt-6">
        <h2 className="font-semibold">Delete your account</h2>
        <p className="text-sm text-slate-600">Deletes the account and everything you have written in Glotty.</p>
        {user.has_password && <Field label="Password" name="password" type="password" autoComplete="current-password" />}
        {remove.error && <Notice kind="error">{remove.error}</Notice>}
        <Button busy={remove.busy}>Delete my account</Button>
      </form>
    </Page>
  );
}
