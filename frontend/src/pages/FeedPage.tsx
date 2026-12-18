import { useLanguage } from "../useLanguage";
import { useEffect, useState, useCallback, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { LogOut, Bookmark, RefreshCw, ChevronDown, AlertTriangle, Inbox, ArrowUp } from "lucide-react";
import client from "../api/client";
import { cachedFeed, rememberFeed, requestFeed } from "../api/feed";
import SummaryCard, { StoryPreview } from "../components/SummaryCard";
import LanguageToggle from "../components/LanguageToggle";
import SearchBar from "../components/SearchBar";

const CATEGORIES = [
  { value: "all",           label: "All" },
  { value: "general",       label: "General" },
  { value: "technology",    label: "Tech" },
  { value: "finance",       label: "Finance" },
  { value: "sports",        label: "Sports" },
  { value: "entertainment", label: "Entertainment" },
  { value: "politics",      label: "Politics" },
];

const PAGE_SIZE = 20;
const POLL_MS   = 60_000;  // re-check for newly summarized stories every 60s

export default function FeedPage() {
  const [stories, setStories]     = useState<StoryPreview[]>([]);
  const [lang, setLang]           = useLanguage();
  const [category, setCategory]   = useState("all");
  const [loading, setLoading]     = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError]         = useState<string | null>(null);
  const [searchMode, setSearchMode]   = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [offset, setOffset]       = useState(0);
  const [hasMore, setHasMore]     = useState(false);
  const [total, setTotal]         = useState(0);
  const [newCount, setNewCount]   = useState(0);   // stories added since last full load
  const generation = useRef(0);
  const pollTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const navigate = useNavigate();

  // ── Full feed load (replaces current list) ──────────────────────────────────
  const cacheKey = `briefit:feed:${lang}:${category}`;
  const [refreshing, setRefreshing] = useState(false);
  const fetchFeed = useCallback(async () => {
    const request = ++generation.current;
    const current = () => request === generation.current;
    const cached = cachedFeed(cacheKey);
    setStories(cached?.stories ?? []);
    setTotal(cached?.total ?? 0);
    setOffset(cached?.stories.length ?? 0);
    setHasMore(false);
    setLoading(!cached);
    setRefreshing(true);
    setLoadingMore(false);
    setError(null);
    setSearchMode(false);
    setSearchQuery("");
    setNewCount(0);
    try {
      const params: Record<string, string | number> = { lang, offset: 0, limit: PAGE_SIZE };
      if (category !== "all") params.category = category;
      const data = await requestFeed(params, current);
      if (!current()) return;
      rememberFeed(cacheKey, data);
      setStories(data.stories);
      setOffset(data.stories.length);
      setHasMore(data.has_more);
      setTotal(data.total);
    } catch {
      if (current()) setError(cached
        ? "Showing the last loaded stories. The feed couldn’t refresh."
        : "The news service isn’t responding. Please try again.");
    } finally {
      if (current()) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [lang, category, cacheKey]);

  // ── Load more (appends to list) ─────────────────────────────────────────────
  async function loadMore() {
    const request = generation.current;
    setError(null);
    setLoadingMore(true);
    try {
      const params: Record<string, string | number> = { lang, offset, limit: PAGE_SIZE };
      if (category !== "all") params.category = category;
      const data = await requestFeed(params, () => request === generation.current);
      if (request !== generation.current) return;
      setStories((prev) => {
        const existingIds = new Set(prev.map((s) => s.id));
        const fresh = data.stories.filter((s: StoryPreview) => !existingIds.has(s.id));
        return [...prev, ...fresh];
      });
      setOffset((o) => o + data.stories.length);
      setHasMore(data.has_more);
      setTotal(data.total);
    } catch {
      if (request !== generation.current) return;
      setError("Couldn't load more. Please try again.");
    } finally {
      if (request === generation.current) setLoadingMore(false);
    }
  }

  // ── Silent poll — picks up stories newly finished by the pipeline ────────────
  const silentPoll = useCallback(async () => {
    if (searchMode || refreshing || loadingMore) return;
    const request = generation.current;
    try {
      const params: Record<string, string> = { lang, limit: String(PAGE_SIZE), offset: "0" };
      if (category !== "all") params.category = category;
      const data = await requestFeed(params, () => request === generation.current, false);
      if (request !== generation.current) return;
      const changed = data.stories.some((item: StoryPreview, index: number) => {
        const previous = stories[index];
        return item.id !== previous?.id || item.published_at !== previous.published_at ||
          item.summary !== previous.summary;
      });
      rememberFeed(cacheKey, data);
      if (changed || data.total !== total || (error && !hasMore)) {
        if ((window.scrollY < 80 && offset <= PAGE_SIZE) || (error && !hasMore)) {
          setStories(data.stories);
          setTotal(data.total);
          setOffset(data.stories.length);
          setHasMore(data.has_more);
          setError(null);
          setNewCount(0);
        }
        else setNewCount(Math.max(1, data.total - total));
      }
    } catch {
      // silent — don't disrupt the user
    }
  }, [lang, category, searchMode, total, stories, refreshing, loadingMore, offset, error, hasMore, cacheKey]);

  // ── Effects ──────────────────────────────────────────────────────────────────
  useEffect(() => {
    if (searchMode && searchQuery) handleSearch(searchQuery);
    else fetchFeed();
    return () => { generation.current++; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lang, category]);

  // Start / reset the poll timer whenever deps change
  useEffect(() => {
    if (pollTimer.current) clearInterval(pollTimer.current);
    pollTimer.current = setInterval(silentPoll, POLL_MS);
    return () => { if (pollTimer.current) clearInterval(pollTimer.current); };
  }, [silentPoll]);

  // ── Search ───────────────────────────────────────────────────────────────────
  async function handleSearch(query: string) {
    if (!query) { fetchFeed(); return; }
    setLoading(true);
    setError(null);
    const request = ++generation.current;
    setLoadingMore(false);
    setRefreshing(false);
    setStories([]);
    setHasMore(false);
    setSearchMode(true);
    setSearchQuery(query);
    setNewCount(0);
    try {
      const res = await client.get("/search", { params: { q: query, lang } });
      if (request !== generation.current) return;
      const mapped: StoryPreview[] = res.data.results.map((r: Record<string, unknown>) => ({
        id:           r.id as number,
        title:        (r.title as string) ?? (r.canonical_title as string) ?? "",
        category:     (r.category as string) ?? "general",
        sentiment:    (r.sentiment as string) ?? "Neutral",
        summary:      (r.summary as string) ?? "",
        language:     (r.language as string) ?? "en",
        source_count: (r.source_count as number) ?? 0,
        created_at:   (r.created_at as string) ?? new Date().toISOString(),
        published_at: (r.published_at as string) ?? (r.created_at as string),
        sources:      (r.sources as StoryPreview["sources"]) ?? [],
      }));
      setStories(mapped);
      setHasMore(false);
    } catch {
      if (request !== generation.current) return;
      setError("Search failed. Please try again.");
    } finally {
      if (request === generation.current) setLoading(false);
    }
  }

  function handleLogout() {
    localStorage.removeItem("briefit_token");
    navigate("/login");
  }

  return (
    <div className="max-w-5xl mx-auto px-4 py-6">

      {/* ── Header ── */}
      <header className="flex items-center justify-between mb-7">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-ocean shadow-md shadow-ocean/30 flex items-center justify-center">
            <span className="text-white font-logo font-normal text-lg">B</span>
          </div>
          <div>
            <h1 className="text-2xl font-black text-ocean tracking-tight leading-none">BriefIt</h1>
            <p className="text-[11px] text-teal font-medium">Your news, distilled</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => navigate("/saved")}
            className="flex items-center gap-1.5 text-sm text-teal hover:text-ocean font-medium transition-colors px-3 py-1.5 rounded-lg hover:bg-teallt/20"
          >
            <Bookmark size={15} />
            Saved
          </button>
          <button
            id="logout-btn"
            onClick={handleLogout}
            className="text-sm text-teal hover:text-ocean font-medium transition-colors flex items-center gap-1.5 px-3 py-1.5 rounded-lg hover:bg-teallt/20"
          >
            <LogOut size={15} /> Log out
          </button>
        </div>
      </header>

      {/* ── Controls ── */}
      <div className="bg-white/60 backdrop-blur-sm border border-teallt/50 rounded-2xl px-4 py-3 mb-5 flex flex-wrap items-center gap-3 shadow-sm">
        <LanguageToggle value={lang} onChange={setLang} />
        <div className="flex flex-wrap gap-1.5">
          {CATEGORIES.map((c) => (
            <button
              key={c.value}
              id={`cat-${c.value}`}
              onClick={() => { setSearchMode(false); setCategory(c.value); if (category === c.value) fetchFeed(); }}
              className={`px-3 py-1 rounded-lg text-xs font-semibold transition-all ${
                category === c.value
                  ? "bg-ocean text-white shadow-sm"
                  : "bg-white/70 border border-teal/30 text-ocean hover:border-ocean hover:bg-teallt/20"
              }`}
            >
              {c.label}
            </button>
          ))}
        </div>
        <div className="flex-1 min-w-[200px]">
          <SearchBar onSearch={handleSearch} />
        </div>
      </div>

      {/* ── New stories banner ── */}
      {newCount > 0 && !searchMode && (
        <button
          onClick={() => fetchFeed()}
          className="w-full mb-4 py-2.5 rounded-xl bg-ocean/10 border border-ocean/30 text-ocean text-sm font-semibold hover:bg-ocean/20 transition-all flex items-center justify-center gap-2"
        >
          <ArrowUp size={14} /> Feed updated — tap to refresh
        </button>
      )}

      {/* ── Search mode banner ── */}
      {searchMode && !loading && (
        <div className="flex items-center justify-between mb-5 px-4 py-2.5 bg-ocean/5 border border-ocean/20 rounded-xl">
          <p className="text-sm text-ocean">
            Results for <span className="font-bold">"{searchQuery}"</span>
            <span className="text-teal ml-1">({stories.length} found)</span>
          </p>
          <button
            onClick={() => fetchFeed()}
            className="text-xs font-semibold text-ocean bg-white/70 border border-ocean/20 px-3 py-1 rounded-lg hover:bg-teallt/20 transition"
          >
            ← Back to feed
          </button>
        </div>
      )}

      {refreshing && (
        <p role="status" className="flex items-center gap-2 mb-4 text-sm text-ocean">
          <RefreshCw size={15} className="animate-spin" />
          {loading ? "Connecting to the news service…" : "Checking for newer stories…"}
        </p>
      )}

      {/* ── Loading skeletons ── */}
      {loading && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="bg-card border border-teal/20 rounded-2xl p-5 animate-pulse">
              <div className="flex justify-between mb-3">
                <div className="h-3 w-20 bg-teal/30 rounded-full" />
                <div className="h-3 w-16 bg-teal/20 rounded-full" />
              </div>
              <div className="h-4 bg-ocean/20 rounded-lg mb-2" />
              <div className="h-4 bg-ocean/15 rounded-lg w-4/5 mb-4" />
              <div className="space-y-1.5">
                <div className="h-3 bg-teal/20 rounded" />
                <div className="h-3 bg-teal/15 rounded w-5/6" />
                <div className="h-3 bg-teal/10 rounded w-3/4" />
              </div>
            </div>
          ))}
        </div>
      )}

      {/* ── Error ── */}
      {!loading && error && (
        <div role="alert" className="mb-4 flex flex-wrap items-center gap-3 bg-white/80 border border-teal/30 rounded-2xl px-5 py-4">
          <AlertTriangle size={20} className="text-red-500 flex-shrink-0" />
          <p className="flex-1 text-ocean text-sm">{error}</p>
          <button className="rounded-xl bg-ocean px-4 py-2 text-sm text-white font-semibold"
            onClick={() => searchMode ? handleSearch(searchQuery) : hasMore ? loadMore() : fetchFeed()}>
            Retry
          </button>
        </div>
      )}

      {/* ── Empty state ── */}
      {!loading && !error && stories.length === 0 && (
        <div className="text-center py-24 flex flex-col items-center gap-3">
          <div className="w-16 h-16 rounded-2xl bg-teallt/30 flex items-center justify-center">
            <Inbox size={28} className="text-teal/50" />
          </div>
          <p className="text-ocean font-semibold text-lg">No stories found</p>
          <p className="text-teal text-sm">
            {searchMode
              ? "Try a different search term."
              : "The pipeline is processing articles — check back in a minute."}
          </p>
        </div>
      )}

      {/* ── Story grid ── */}
      {!loading && stories.length > 0 && (
        <>
          <div className="flex items-center justify-between mb-4">
            <p className="text-xs text-teal font-medium uppercase tracking-widest">
              {searchMode ? "Search results" : "Latest stories"}
            </p>
            <span className="text-xs text-teal/70 bg-teallt/20 px-2 py-0.5 rounded-full">
              {stories.length}{!searchMode && total > 0 ? ` / ${total}` : ""} stories
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {stories.map((story, idx) => (
              <SummaryCard requestedLanguage={lang}
                key={story.id}
                story={story}
                onNavigate={() =>
                  navigate(`/story/${story.id}`, {
                    state: {
                      storyIds: stories.map((s) => s.id),
                      currentIndex: idx,
                    },
                  })
                }
              />
            ))}
          </div>

          {/* ── Load more button ── */}
          {!searchMode && hasMore && (
            <div className="mt-8 flex justify-center">
              <button
                id="load-more-btn"
                onClick={loadMore}
                disabled={loadingMore}
                className="flex items-center gap-3 px-8 py-3 rounded-2xl bg-ocean text-white font-semibold
                           hover:bg-ocean/90 active:scale-95 transition-all shadow-md shadow-ocean/20
                           disabled:opacity-60 disabled:cursor-not-allowed"
              >
                {loadingMore ? (
                  <><RefreshCw size={16} className="animate-spin" /> Loading…</>
                ) : (
                  <><ChevronDown size={16} /> Load more stories</>
                )}
              </button>
            </div>
          )}

          {/* ── End of list ── */}
          {!searchMode && !refreshing && !error && !hasMore && stories.length > 0 && (
            <p className="text-center text-xs text-teal/60 mt-8 pb-4">
              You've seen all {total} available stories.
              The pipeline adds more every hour.
            </p>
          )}
        </>
      )}
    </div>
  );
}
