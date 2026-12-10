import { createGlotty } from "@glotty/api";

/** The API's base URL, fixed at build time (NEXT_PUBLIC_API_URL). */
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** One client per browser tab: it holds the access token in memory. */
export const glotty = createGlotty({ baseUrl: API_URL, client: "web" });
