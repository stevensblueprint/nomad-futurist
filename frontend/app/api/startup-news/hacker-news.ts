import type { StartupNewsTopic, StartupStory } from "../../../lib/startup-news";

const CACHE_SECONDS = 900;
const MAX_STORIES = 6;
const DAY_SECONDS = 86_400;
const startupTitle = /\b(?:start[ -]?ups?|venture capital|seed funding|pre[ -]seed|series [a-d])\b/i;
const edgeTitle = /\b(?:edge computing|edge infrastructure|edge ai|edge inference|edge devices|edge cloud)\b/i;

/** Fetch and normalize one topic from the Hacker News Algolia story index. */
export async function getStories(topic: StartupNewsTopic): Promise<StartupStory[]> {
  const edgeTopic = topic === "edge-computing";
  const titlePattern = edgeTopic ? edgeTitle : startupTitle;
  const oldestDay = Math.floor(Date.now() / (DAY_SECONDS * 1000)) - 90;
  const url = new URL("https://hn.algolia.com/api/v1/search_by_date");
  url.search = new URLSearchParams({
    query: edgeTopic ? "edge computing" : "startup",
    tags: "story",
    restrictSearchableAttributes: "title",
    numericFilters: `points>=8,created_at_i>=${oldestDay * DAY_SECONDS}`,
    hitsPerPage: "40",
  }).toString();

  const response = await fetch(url, {
    next: { revalidate: CACHE_SECONDS },
    signal: AbortSignal.timeout(4500),
  });
  if (!response.ok) throw new Error("News provider request failed");

  const payload: { hits?: unknown } = await response.json();
  if (!Array.isArray(payload?.hits)) throw new Error("Invalid news provider response");

  const stories: StartupStory[] = [];
  const seen = new Set<string>();
  for (const hit of payload.hits) {
    const story = parseStory(hit);
    if (!story || !titlePattern.test(story.title)) continue;
    const [pageUrl, fragment = ""] = story.url.split("#", 2);
    // Section anchors share an article, but hash routes can identify different articles.
    const articleKey = fragment.startsWith("/") || fragment.startsWith("!") ? story.url : pageUrl;
    if (seen.has(articleKey)) continue;
    seen.add(articleKey);
    stories.push(story);
    if (stories.length === MAX_STORIES) break;
  }

  return stories;
}

function parseStory(value: unknown): StartupStory | null {
  if (!value || typeof value !== "object") return null;
  const hit = value as Record<string, unknown>;
  if (
    typeof hit.objectID !== "string" || !/^\d+$/.test(hit.objectID) ||
    typeof hit.title !== "string" || !hit.title.trim() ||
    typeof hit.created_at !== "string" || !Number.isFinite(Date.parse(hit.created_at)) ||
    typeof hit.url !== "string"
  ) return null;

  let link: URL;
  try {
    link = new URL(hit.url);
  } catch {
    return null;
  }
  if (!["http:", "https:"].includes(link.protocol) || link.username || link.password) return null;
  const discussionUrl = `https://news.ycombinator.com/item?id=${hit.objectID}`;
  return {
    id: `hacker-news:${hit.objectID}`,
    title: hit.title.trim(),
    url: link.href,
    publisher: link.hostname.replace(/^www\./, ""),
    postedAt: new Date(hit.created_at).toISOString(),
    source: "Hacker News",
    secondaryLink: { label: "Hacker News discussion", url: discussionUrl },
  };
}
