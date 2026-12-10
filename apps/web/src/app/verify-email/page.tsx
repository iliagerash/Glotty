"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { Notice, Page, TextLink } from "@/components/ui";
import { useSession } from "@/components/session";
import { glotty } from "@/lib/glotty";

function Verify() {
  const token = useSearchParams().get("token") ?? "";
  const { user, reload } = useSession();
  const [state, setState] = useState<"working" | "done" | "failed">("working");
  const sent = useRef(false);

  useEffect(() => {
    // The link works once: don't spend it twice (React runs effects twice in development).
    if (sent.current) return;
    sent.current = true;
    glotty.verifyEmail(token).then(
      () => setState("done"),
      () => setState("failed"),
    );
  }, [token]);

  useEffect(() => {
    if (state === "done" && user) void reload();
  }, [state, user, reload]);

  if (state === "working") return <Notice kind="info">Confirming…</Notice>;
  if (state === "failed") return <Notice kind="error">This link is invalid or has expired. You can ask for a new one on your account page.</Notice>;
  return (
    <Notice kind="info">
      Your email is confirmed. <TextLink href="/">Continue</TextLink>
    </Notice>
  );
}

export default function VerifyEmail() {
  return (
    <Page title="Confirm your email">
      <Suspense>
        <Verify />
      </Suspense>
    </Page>
  );
}
