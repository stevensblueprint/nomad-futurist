import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Home from "../app/(protected)/page";
import ProtectedLayout from "../app/(protected)/layout";
import StartupNews from "../app/(protected)/StartupNews";
import { GET } from "../app/api/startup-news/route";
import type { StartupStory } from "../app/startup-news";
import { GROUPS } from "../lib/roles";

const mocks = vi.hoisted(() => ({
  fetch: vi.fn(),
  fetchAuthSession: vi.fn(),
  replace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mocks.replace }),
  usePathname: () => "/",
}));

vi.mock("aws-amplify/auth", () => ({
  fetchAuthSession: mocks.fetchAuthSession,
  signOut: vi.fn(),
}));

const story: StartupStory = {
  id: "hacker-news:123",
  title: "An infrastructure startup expands",
  url: "https://publisher.example/startup",
  publisher: "publisher.example",
  postedAt: "2026-11-17T12:00:00.000Z",
  source: "Hacker News",
  secondaryLink: {
    label: "Hacker News discussion",
    url: "https://news.ycombinator.com/item?id=123",
  },
};

function newsResponse(title = story.title) {
  return Response.json({ stories: [{ ...story, title }] });
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal("fetch", mocks.fetch);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("news on the protected home page", () => {
  it.each(Object.values(GROUPS))("shows live news to a signed-in %s user", async (group) => {
    mocks.fetchAuthSession.mockResolvedValue({
      tokens: { accessToken: {}, idToken: { payload: { "cognito:groups": [group] } } },
    });
    mocks.fetch.mockResolvedValueOnce(newsResponse());

    render(<ProtectedLayout><Home /></ProtectedLayout>);

    const feed = await screen.findByRole("region", { name: "Startup news" });
    expect(await within(feed).findByRole("heading", { name: story.title })).toBeInTheDocument();
    expect(within(feed).getByRole("link", { name: "Read the article" })).toHaveAttribute("href", story.url);
    expect(within(feed).getByRole("link", { name: "Hacker News discussion" })).toHaveAttribute("href", story.secondaryLink!.url);

    const projectAction = screen.queryByRole("button", { name: "Register your project" });
    if (group === GROUPS.founders) {
      expect(projectAction).toBeInTheDocument();
    } else {
      expect(projectAction).toBeNull();
    }
  });

  it("does not request the feed before sign-in", async () => {
    mocks.fetchAuthSession.mockResolvedValue({ tokens: undefined });
    render(<ProtectedLayout><Home /></ProtectedLayout>);

    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/sign-in"));
    expect(screen.queryByRole("region", { name: "Startup news" })).toBeNull();
    expect(mocks.fetch).not.toHaveBeenCalled();
  });
});

describe("startup news updates", () => {
  const day = 24 * 60 * 60 * 1000;
  const cacheWindow = 15 * 60 * 1000;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-09T15:00:00.000Z"));
  });

  function advance(ms: number) {
    return act(async () => { await vi.advanceTimersByTimeAsync(ms); });
  }

  it("loads once on mount and repeats the refresh every 24 hours", async () => {
    mocks.fetch
      .mockResolvedValueOnce(newsResponse())
      .mockResolvedValueOnce(newsResponse("Next day's headline"))
      .mockResolvedValueOnce(newsResponse("Third day's headline"));
    render(<StrictMode><StartupNews /></StrictMode>);

    expect(screen.getByText("Loading startup news…")).toBeInTheDocument();
    await advance(0);
    expect(mocks.fetch).toHaveBeenCalledTimes(1);
    expect(screen.getByText(story.title)).toBeInTheDocument();
    expect(screen.getByText(/Last refreshed at/).querySelector("time")).toHaveAttribute("datetime", "2026-12-09T15:00:00.000Z");

    await advance(day - 1);
    expect(mocks.fetch).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(screen.getByText("Next day's headline")).toBeInTheDocument();
    await advance(day);
    expect(screen.getByText("Third day's headline")).toBeInTheDocument();
    expect(mocks.fetch).toHaveBeenCalledTimes(3);
  });

  it("refreshes on return after 15 minutes and avoids overlapping requests", async () => {
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    let finish!: (response: Response) => void;
    mocks.fetch
      .mockResolvedValueOnce(newsResponse())
      .mockReturnValueOnce(new Promise<Response>((resolve) => { finish = resolve; }));
    render(<StartupNews />);
    await advance(0);

    await advance(cacheWindow - 1);
    fireEvent(document, new Event("visibilitychange"));
    expect(mocks.fetch).toHaveBeenCalledTimes(1);
    visibility.mockReturnValue("hidden");
    await advance(1);
    fireEvent(document, new Event("visibilitychange"));
    expect(mocks.fetch).toHaveBeenCalledTimes(1);

    visibility.mockReturnValue("visible");
    fireEvent(document, new Event("visibilitychange"));
    fireEvent.focus(window);
    expect(mocks.fetch).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Refreshing startup news…")).toBeInTheDocument();
    expect(screen.getByText(story.title)).toBeInTheDocument();
    vi.setSystemTime(Date.now() + cacheWindow);
    fireEvent.focus(window);
    expect(mocks.fetch).toHaveBeenCalledTimes(2);

    await act(async () => finish(newsResponse("New startup headline")));
    expect(screen.getByText("New startup headline")).toBeInTheDocument();
  });

  it("keeps the last good stories and timestamp through an outage and retries", async () => {
    mocks.fetch
      .mockResolvedValueOnce(newsResponse())
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(newsResponse("Recovered startup headline"));
    render(<StartupNews />);
    await advance(0);
    await advance(day);

    expect(screen.getByText(story.title)).toBeInTheDocument();
    expect(screen.getByText(/Last refreshed at/).querySelector("time")).toHaveAttribute("datetime", "2026-12-09T15:00:00.000Z");
    expect(screen.getByText(/Showing stories from the last successful refresh/)).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Retry news" })));
    expect(screen.getByText("Recovered startup headline")).toBeInTheDocument();
    expect(screen.queryByText(story.title)).toBeNull();
    expect(screen.getByText(/Last refreshed at/).querySelector("time")).toHaveAttribute("datetime", "2026-12-10T15:00:00.000Z");
  });

  it("times out a stalled request and shows a sample until a retry succeeds", async () => {
    mocks.fetch
      .mockReturnValueOnce(new Promise<Response>(() => {}))
      .mockResolvedValueOnce(newsResponse());
    render(<StartupNews />);
    await advance(0);

    await advance(8000);
    expect(mocks.fetch.mock.calls[0][1].signal.aborted).toBe(true);
    expect(screen.getByText("News · Sample")).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Retry news" })));
    expect(screen.getByText(story.title)).toBeInTheDocument();
    expect(screen.queryByText("News · Sample")).toBeNull();
  });

  it("cancels the old topic request and shows a topic-specific sample for an empty feed", async () => {
    let finishOldRequest!: (response: Response) => void;
    mocks.fetch
      .mockReturnValueOnce(new Promise<Response>((resolve) => { finishOldRequest = resolve; }))
      .mockResolvedValueOnce(Response.json({ stories: [] }));
    render(<StartupNews />);
    await advance(0);

    fireEvent.change(screen.getByRole("combobox", { name: "Topic" }), { target: { value: "edge-computing" } });
    expect(mocks.fetch.mock.calls[0][1].signal.aborted).toBe(true);
    await advance(0);
    expect(mocks.fetch).toHaveBeenLastCalledWith("/api/startup-news?topic=edge-computing", expect.anything());
    expect(screen.getByText("Taking edge infrastructure closer to the customer")).toBeInTheDocument();
    await act(async () => finishOldRequest(newsResponse()));
    expect(screen.queryByText(story.title)).toBeNull();
  });

  it("shows attribution for another source without a secondary link", async () => {
    mocks.fetch.mockResolvedValueOnce(Response.json({
      stories: [{ ...story, id: "example:123", source: "Example feed", secondaryLink: undefined }],
    }));
    render(<StartupNews />);
    await advance(0);

    expect(screen.getByText("News · Example feed")).toBeInTheDocument();
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });

  it("cancels the pending request and clears the timers and listeners on unmount", async () => {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    mocks.fetch.mockReturnValue(new Promise<Response>(() => {}));
    const { unmount } = render(<StartupNews />);
    await advance(0);
    const signal = mocks.fetch.mock.calls[0][1].signal as AbortSignal;

    unmount();
    expect(signal.aborted).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
    await advance(day);
    fireEvent(document, new Event("visibilitychange"));
    fireEvent.focus(window);
    expect(mocks.fetch).toHaveBeenCalledTimes(1);
  });
});

describe("startup news API", () => {
  it("returns unique attributed stories with the existing cache policy", async () => {
    const hit = {
      objectID: "123",
      title: story.title,
      url: `${story.url}#overview`,
      created_at: story.postedAt,
    };
    mocks.fetch.mockResolvedValueOnce(Response.json({
      hits: [
        hit,
        { ...hit, objectID: "124", url: `${story.url}#duplicate` },
        { ...hit, objectID: "125", url: "javascript:alert(1)" },
        { ...hit, objectID: "126", created_at: "invalid" },
        { ...hit, objectID: "127", title: "Unrelated headline", url: "https://publisher.example/other" },
      ],
    }));

    const response = await GET(new Request("http://localhost/api/startup-news"));
    expect(response.status).toBe(200);
    expect(response.headers.get("Cache-Control")).toBe("public, max-age=60, s-maxage=900");
    expect(await response.json()).toEqual({ stories: [{ ...story, url: hit.url }] });
    const [upstream, init] = mocks.fetch.mock.calls[0];
    expect(upstream.hostname).toBe("hn.algolia.com");
    expect(upstream.searchParams.get("query")).toBe("startup");
    expect(init.next.revalidate).toBe(900);
  });

  it("keeps distinct fragment routes and deduplicates repeated destinations", async () => {
    const urls = ["https://publisher.example/#/startup-launch", "https://publisher.example/#!/seed-funding"];
    mocks.fetch.mockResolvedValueOnce(Response.json({
      hits: [...urls, urls[0]].map((url, index) => ({
        objectID: String(index + 1),
        title: story.title,
        url,
        created_at: story.postedAt,
      })),
    }));

    const response = await GET(new Request("http://localhost/api/startup-news"));
    const { stories }: { stories: StartupStory[] } = await response.json();
    expect(stories.map(({ url }) => url)).toEqual(urls);
  });

  it("rejects unknown topics and sends uncached errors when the provider fails", async () => {
    const rejected = await GET(new Request("http://localhost/api/startup-news?topic=unknown"));
    expect(rejected.status).toBe(400);
    expect(mocks.fetch).not.toHaveBeenCalled();

    mocks.fetch.mockResolvedValueOnce(new Response(null, { status: 429 }));
    const unavailable = await GET(new Request("http://localhost/api/startup-news?topic=edge-computing"));
    expect(unavailable.status).toBe(503);
    expect(unavailable.headers.get("Cache-Control")).toBe("no-store");
    expect(mocks.fetch.mock.calls[0][0].searchParams.get("query")).toBe("edge computing");
  });
});
