export type StartupNewsTopic = "startups" | "edge-computing";

export type StartupStory = {
  id: string;
  title: string;
  url: string;
  publisher: string;
  postedAt: string;
  source: string;
  secondaryLink?: { label: string; url: string };
};
