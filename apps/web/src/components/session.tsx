"use client";

import type { User } from "@glotty/api";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { glotty } from "@/lib/glotty";

interface Session {
  /** undefined while the session is being restored from the refresh cookie. */
  user: User | null | undefined;
  setUser: (user: User | null) => void;
  reload: () => Promise<void>;
}

const SessionContext = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null | undefined>(undefined);

  useEffect(() => {
    glotty.restore().then(setUser, () => setUser(null));
  }, []);

  const reload = useCallback(async () => {
    setUser(await glotty.me().catch(() => null));
  }, []);

  return <SessionContext.Provider value={{ user, setUser, reload }}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession outside SessionProvider");
  return session;
}
