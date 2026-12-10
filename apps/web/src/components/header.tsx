"use client";

import Link from "next/link";
import { useSession } from "./session";

export function Header() {
  const { user } = useSession();
  return (
    <header className="border-b border-slate-200 bg-white">
      <nav className="mx-auto flex max-w-3xl items-center justify-between px-4 py-3">
        <Link href="/" className="font-semibold">
          Glotty
        </Link>
        <div className="flex gap-4 text-sm">
          {user && <Link href="/practice">Practice</Link>}
          {user && <Link href="/try">Detector</Link>}
          {user === undefined ? null : user ? <Link href="/account">{user.email}</Link> : <Link href="/sign-in">Sign in</Link>}
        </div>
      </nav>
    </header>
  );
}
