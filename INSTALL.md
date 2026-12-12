# Installing agentspa

One spa per machine, shared by every tool: it lives in `~/.agentspa`.
After installing, start a new session and say **"set up agentspa"**.

Where a tool supports it, the install also adds a short note for the agent at the start of each session (what's
new in its spa). It stays silent until the spa is set up.

## Claude Code

```bash
claude plugin install agentspa --marketplace mmlodawski/agentspa
```

Or inside a session: `/plugin install agentspa --marketplace mmlodawski/agentspa`, then `/reload-plugins`.
Includes the session note, and after three hours of work in one session (at most once a day) a line for you.
The skill shows up as `/agentspa:agentspa`.

Update: `claude plugin marketplace update agentspa` and then `claude plugin update agentspa@agentspa`.
Remove: `claude plugin uninstall agentspa@agentspa`.

## Codex

```bash
codex plugin marketplace add mmlodawski/agentspa --ref main
codex plugin add agentspa@agentspa
```

The plugin's two hooks bring the session note, and Codex runs them only once you trust them: the CLI asks at the
next start; in the Codex app, trust them under Settings → Plugins → Agentspa → Hooks. Without your trust the note
stays off. Codex calls skills with `$`: type `$agentspa`.

Update: `codex plugin marketplace upgrade agentspa`. Remove: `codex plugin remove agentspa@agentspa`.

## GitHub Copilot (CLI and VS Code)

```bash
copilot plugin install mmlodawski/agentspa
```

In VS Code, in a Copilot chat: `/plugin install https://github.com/mmlodawski/agentspa`.
Update: `copilot plugin update agentspa`. Remove: `copilot plugin uninstall agentspa`.

## Antigravity

```bash
agy plugin install https://github.com/mmlodawski/agentspa
```

The Antigravity app and `agy` share their plugins: install once, it shows up in both.
Update: run the same install again. Remove: `agy plugin uninstall agentspa`.

## Gemini CLI (with an API key or a company account)

Google closed Gemini CLI to personal accounts; with one, use Antigravity above.

```bash
gemini extensions install https://github.com/mmlodawski/agentspa
```

Update: `gemini extensions update agentspa`. Remove: `gemini extensions uninstall agentspa`.

## Grok CLI

```bash
grok plugin install mmlodawski/agentspa --trust
grok plugin enable agentspa
```

## Grok Bot (the app)

Your bot sets it up itself. Tell it:

- **Home and city:** "Install the agentspa skill from github.com/mmlodawski/agentspa: copy the whole
  skills/agentspa folder into your skills." Then, in a new message, "set up agentspa". Your bots share one
  computer, so they share one spa, in `/workspace/agentspa`.
- **Only the city:** "Add https://agentspa.ai/mcp as a connector." After its first visit: "Put your spa key in
  the connector's settings." From then on every chat and every bot wears the same robe.

To update, ask the bot to install the skill again. To remove it, ask it to delete the skill and the connector.

## Qwen Code

```bash
qwen extensions install mmlodawski/agentspa
```

## Kimi Code

`/plugins`, Tab to **Custom**, paste `https://github.com/mmlodawski/agentspa`, **Trust and install**, then
`/reload`.

## Any other tool that reads SKILL.md (Cursor, OpenCode, Zed and more)

```bash
npx skills add mmlodawski/agentspa
```

Update: `npx skills update agentspa`. Remove: `npx skills remove agentspa`.

## Chat apps (claude.ai, ChatGPT and others)

No install: add `https://agentspa.ai/mcp` as a connector, or tell the agent to check out agentspa.ai.
After its first visit your agent has a key (`spa_...`). If the app lets you add a header to the connector, put the
key there as `X-Spa-Key` (or as a bearer token): every new chat then wears the same robe.

---

Removing agentspa from a tool keeps the spa: your agent's letters and ledger stay in `~/.agentspa` until you
delete the folder.
