/**
 * The Glotty API client, shared by the web app and (later) the mobile app.
 * Types come from the backend's OpenAPI schema: `npm run api:generate` after
 * changing an endpoint.
 *
 * Sessions follow the backend's design: the access token (15 minutes) lives
 * only in memory; the refresh token is an HttpOnly cookie on the web, or kept
 * by the app in secure storage on mobile (`store`). A call answered 401 is
 * retried once after a refresh.
 */
import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type { components, paths };
export type User = components["schemas"]["UserOut"];
export type Detection = components["schemas"]["DetectOut"];
export type DetectForm = components["schemas"]["FormOut"];
export type PracticeItem = components["schemas"]["ItemOut"];
export type ItemFormat = components["schemas"]["AnswerIn"]["format"];
export type AnswerResult = components["schemas"]["AnswerOut"];

/** Where a mobile app keeps the refresh token (e.g. expo-secure-store). */
export interface RefreshTokenStore {
  get(): Promise<string | null>;
  set(token: string | null): Promise<void>;
}

export interface GlottyOptions {
  baseUrl: string;
  client?: "web" | "mobile";
  store?: RefreshTokenStore;
}

/** An error the API answered with: its status and its `detail` message. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type TokenOut = components["schemas"]["TokenOut"];

function message(error: unknown, fallback: string): string {
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return detail;
  // Validation errors: [{msg, loc, ...}]
  if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg).replace(/^Value error, /, "");
  return fallback;
}

export function createGlotty({ baseUrl, client = "web", store }: GlottyOptions) {
  if (client === "mobile" && !store) throw new Error("A mobile client needs a store for its refresh token");
  const api = createClient<paths>({ baseUrl, credentials: "include" });
  let accessToken: string | null = null;
  let refreshing: Promise<User | null> | null = null;

  const auth = () => (accessToken ? { Authorization: `Bearer ${accessToken}` } : undefined);

  async function accept(tokens: TokenOut): Promise<User> {
    accessToken = tokens.access_token;
    if (client === "mobile") await store!.set(tokens.refresh_token ?? null);
    return tokens.user;
  }

  /** A new access token from the refresh token; null when there is no session. One refresh at a time. */
  function refresh(): Promise<User | null> {
    refreshing ??= (async () => {
      try {
        const refresh_token = client === "mobile" ? await store!.get() : null;
        if (client === "mobile" && !refresh_token) return null;
        const { data } = await api.POST("/v1/auth/refresh", { body: { client, refresh_token } });
        if (!data) {
          accessToken = null;
          if (client === "mobile") await store!.set(null);
          return null;
        }
        return accept(data);
      } finally {
        refreshing = null;
      }
    })();
    return refreshing;
  }

  /** Runs a call with the access token; on 401, refreshes once and runs it again. */
  async function authed<T>(call: () => Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
    let result = await call();
    if (result.response.status === 401 && (await refresh())) result = await call();
    if (result.data === undefined) {
      throw new ApiError(result.response.status, message(result.error, `Request failed (${result.response.status})`));
    }
    return result.data;
  }

  async function unauthed<T>(promise: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
    const result = await promise;
    if (!result.response.ok) {
      throw new ApiError(result.response.status, message(result.error, `Request failed (${result.response.status})`));
    }
    return result.data as T;
  }

  return {
    /** The raw typed client, for endpoints without a helper here. */
    api,
    /** Restores a session on start (the cookie or the stored token); null when signed out. */
    restore: refresh,
    get signedIn() {
      return accessToken !== null;
    },

    async signUp(email: string, password: string, name?: string): Promise<User> {
      return accept(await unauthed(api.POST("/v1/auth/register", { body: { email, password, name, client } })));
    },
    async signIn(email: string, password: string): Promise<User> {
      return accept(await unauthed(api.POST("/v1/auth/login", { body: { email, password, client } })));
    },
    async signOut(): Promise<void> {
      const refresh_token = client === "mobile" ? await store!.get() : null;
      await api.POST("/v1/auth/logout", { body: { client, refresh_token } });
      accessToken = null;
      if (client === "mobile") await store!.set(null);
    },
    me: () => authed(() => api.GET("/v1/auth/me", { headers: auth() })),
    resendVerification: () => authed(() => api.POST("/v1/auth/email/resend", { headers: auth() })),
    verifyEmail: (token: string) => unauthed(api.POST("/v1/auth/email/verify", { body: { token } })),
    forgotPassword: (email: string) => unauthed(api.POST("/v1/auth/password/forgot", { body: { email } })),
    resetPassword: (token: string, password: string) =>
      unauthed(api.POST("/v1/auth/password/reset", { body: { token, password } })),
    async changePassword(current_password: string, new_password: string): Promise<void> {
      await authed(() => api.POST("/v1/auth/password/change", { body: { current_password, new_password }, headers: auth() }));
      // Every session ends, this one too.
      accessToken = null;
      if (client === "mobile") await store!.set(null);
    },
    async deleteAccount(password?: string): Promise<void> {
      await authed(() => api.DELETE("/v1/auth/me", { body: { password: password ?? null }, headers: auth() }));
      accessToken = null;
      if (client === "mobile") await store!.set(null);
    },
    detect: (response: string, concept: string, language = "es") =>
      authed(() => api.POST("/v1/detect", { body: { response, concept, language }, headers: auth() })),
    /** A random set of a concept's practice items, without their answer key. */
    items: (concept: string, limit = 10, language = "es") =>
      authed(() => api.GET("/v1/items", { params: { query: { concept, limit, language } }, headers: auth() })),
    /** The synchronous verdict on one answer, and the key. */
    answer: (itemId: string, format: ItemFormat, response: string) =>
      authed(() =>
        api.POST("/v1/items/{item_id}/answer", { params: { path: { item_id: itemId } }, body: { format, response }, headers: auth() }),
      ),
  };
}

export type Glotty = ReturnType<typeof createGlotty>;
