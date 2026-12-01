// Mock data until the Rust server exists. Shapes match the planned API.
export type Shape = "round" | "square" | "tall" | "wide";

export interface Bot {
  id: string;
  name: string;
  role: string;
  color: string;
  shape: Shape;
  harness: string;
  model: string;
  status: "idle" | "working" | "needs-you" | "error";
  activity: string; // what it's doing right now
  last: string; // last line in the roster
  time: string;
  apps_off?: string[]; // app ids this bot may not use
}

export type Message =
  | { kind: "user"; text: string; time: string; id?: number; sender?: string | null }
  | { kind: "bot"; text: string; time: string; id?: number; sender?: string | null }
  | { kind: "error"; text: string; id?: number }
  | { kind: "step"; tool: string; detail: string; id?: number }
  | { kind: "approval"; action: string; detail: string; id?: number };

export interface Routine {
  name: string;
  when: string;
  paused?: boolean;
}

export const MODELS: Record<string, string[]> = {
  "claude-code": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"],
  codex: ["gpt-5.5", "gpt-5.5-mini"],
};

export const bots: Bot[] = [
  {
    id: "atlas", name: "Atlas", role: "Chief of staff", color: "#5b5bd6", shape: "round",
    harness: "claude-code", model: "claude-opus-5-5", status: "needs-you",
    activity: "Waiting for your OK", last: "Morning brief is ready. One email needs your yes.", time: "8:02",
  },
  {
    id: "scout", name: "Scout", role: "Research", color: "#12a594", shape: "tall",
    harness: "claude-code", model: "claude-sonnet-5-5", status: "working",
    activity: "Reading 6 sources", last: "Comparing 4 open-source computer-use tools.", time: "8:15",
  },
  {
    id: "forge", name: "Forge", role: "Developer", color: "#e54d2e", shape: "square",
    harness: "claude-code", model: "claude-opus-5-5", status: "idle",
    activity: "Idle", last: "Fixed the deploy script. Tests pass.", time: "Yesterday",
  },
  {
    id: "penny", name: "Penny", role: "Finance", color: "#ffb224", shape: "wide",
    harness: "codex", model: "gpt-5.5", status: "idle",
    activity: "Idle", last: "12 receipts logged. Missing Tuesday's taxi.", time: "Mon",
  },
];

export const chats: Record<string, Message[]> = {
  atlas: [
    { kind: "user", text: "Give me my morning brief and clear the easy emails.", time: "7:58" },
    { kind: "step", tool: "memory", detail: "Read your rules: keep briefs short, ask before sending email" },
    { kind: "step", tool: "gmail", detail: "Searched inbox: 14 new, 3 need a reply" },
    { kind: "step", tool: "calendar", detail: "Today: 2 meetings, focus block 13:00–16:00" },
    {
      kind: "bot", time: "8:02",
      text: "**Brief**\n- 2 meetings: design sync 10:00, 1:1 with Ana 15:30\n- Archived 11 newsletters\n- 3 replies drafted\n\nOne reply goes to a client, so I need your OK first.",
    },
    { kind: "approval", action: "Send email", detail: "To: ana@client.com · Re: Friday demo · \"Friday 14:00 works, I'll send the deck Thursday.\"" },
  ],
  scout: [
    { kind: "user", text: "Find the best open-source tools for browser and computer use.", time: "8:10" },
    { kind: "step", tool: "web_search", detail: "\"open source computer use agent 2026\"" },
    { kind: "step", tool: "browser", detail: "Opened github.com/vercel-labs/agent-browser" },
  ],
  forge: [
    { kind: "user", text: "The deploy script fails on a fresh VPS.", time: "Yesterday" },
    { kind: "step", tool: "shell", detail: "bash deploy/setup.sh → exit 1 (missing build-essential)" },
    { kind: "bot", text: "Fixed: the script now installs build tools first. Ran it on a clean VM, it passes.", time: "Yesterday" },
  ],
  penny: [{ kind: "bot", text: "12 receipts logged to the Finance sheet. Still missing Tuesday's taxi.", time: "Mon" }],
};

export const routines: Record<string, Routine[]> = {
  atlas: [
    { name: "Morning brief", when: "Every day at 8:00" },
    { name: "Inbox cleanup", when: "Weekdays at 18:00" },
  ],
  scout: [{ name: "AI news digest", when: "Every Monday at 9:00" }],
  forge: [{ name: "Health check", when: "Every 8 hours" }],
  penny: [{ name: "Receipt sweep", when: "Every Friday at 17:00", paused: true }],
};

export const memory: Record<string, string[]> = {
  atlas: ["Rule: ask before sending any email", "Prefers short briefs", "Time zone: Europe/Budapest (shared)"],
  scout: ["Prefers open-source tools", "Cite sources with links"],
  forge: ["Repo: nova-bot", "Rust for the backend"],
  penny: ["Use the work card for conferences"],
};
