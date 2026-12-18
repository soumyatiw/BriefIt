import axios from "axios";
import type { StoryPreview } from "../components/SummaryCard";
import client from "./client";

export interface FeedPageData {
  stories: StoryPreview[];
  total: number;
  has_more: boolean;
}

export async function requestFeed(
  params: Record<string, string | number>,
  current: () => boolean,
  retry = true,
): Promise<FeedPageData> {
  for (const delay of retry ? [0, 2000, 6000] : [0]) {
    if (delay) await new Promise(resolve => setTimeout(resolve, delay));
    if (!current()) break;
    try {
      const { data } = await client.get<FeedPageData>("/feed", { params, timeout: 35000 });
      if (!Array.isArray(data?.stories)) throw new Error("Unexpected feed response");
      return data;
    } catch (error) {
      if (!axios.isAxiosError(error)) throw error;
      const status = error.response?.status;
      if (status && ![408, 500, 502, 503, 504].includes(status)) throw error;
    }
  }
  throw new Error("Feed unavailable");
}

// Only the public first page is cached. Never mix languages or categories.
export function cachedFeed(key: string): FeedPageData | null {
  try {
    const entry = JSON.parse(sessionStorage.getItem(key) || "null");
    if (entry?.expires > Date.now() && Array.isArray(entry.data?.stories)
        && entry.data.stories.length) return entry.data;
  } catch { /* Storage may be disabled. */ }
  return null;
}

export function rememberFeed(key: string, data: FeedPageData) {
  try {
    sessionStorage.setItem(key, JSON.stringify({ data, expires: Date.now() + 3600000 }));
  } catch { /* A full cache must not block live results. */ }
}
