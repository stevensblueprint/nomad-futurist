import type { StartupNewsTopic } from "../../../lib/startup-news";
import { getStories } from "./hacker-news";

const CACHE_SECONDS = 900;

export async function GET(request: Request) {
  const requestedTopic = new URL(request.url).searchParams.get("topic");
  if (requestedTopic !== null && requestedTopic !== "startups" && requestedTopic !== "edge-computing") {
    return Response.json({ error: "Unknown news topic." }, { status: 400 });
  }

  const topic: StartupNewsTopic = requestedTopic ?? "startups";
  try {
    const stories = await getStories(topic);
    return Response.json({ stories }, {
      headers: { "Cache-Control": `public, max-age=60, s-maxage=${CACHE_SECONDS}` },
    });
  } catch {
    return Response.json({ error: "Startup news is temporarily unavailable." }, {
      status: 503,
      headers: { "Cache-Control": "no-store" },
    });
  }
}
