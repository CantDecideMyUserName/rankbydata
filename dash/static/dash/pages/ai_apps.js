window.aiApps = (url, newKey, signIn) => {
  const key = newKey || "YOUR_KEY",
    bearer = `Bearer ${key}`,
    headers = { Authorization: bearer },
    http = /^http:/.test(url),
    own = /^http:\/\/(localhost|127\.0\.0\.1)[:/]/.test(url);
  const J = (o) => JSON.stringify(o, null, 2),
    named = (o) => ({ "rank-by-data": o }),
    servers = (o) => J({ mcpServers: named(o) }),
    esc = (s) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`),
    c = (s) => `<code>${esc(s)}</code>`,
    b = (s) => `<b>${s}</b>`,
    a = (to) => `<a class="lk at0" href="https://${to}" target="_blank" rel="noopener">${to}</a>`;
  const ask = 'Ask it: "Use Rank by Data to list my sites."',
    run = "Run this in a terminal.",
    setKey = `In a terminal, run ${c(`export RANK_BY_DATA_KEY="${key}"`)}.`,
    // most files hold other servers
    addTo = (top) => `Add this. If the file already has ${c(top)}, add only the ${c("rank-by-data")} part inside it.`,
    file = (path, top, win) => [
      `Open ${c(path)}${win ? `, or ${c(win)} on Windows` : ""}. Make the file if it is not there.`,
      addTo(top),
    ],
    nameIt = `Type the name ${c("rank-by-data")} and paste this address.`;
  // same steps, one differs
  const fields = (before, withKey, withSign, after) => ({
      key: [[...before, withKey, ...after], url],
      sign: [[...before, withSign, ...after], url],
    }),
    config = (before, make, signStep, after) => ({
      key: [[...before, ...(after || []), ask], make({ headers })],
      sign: [[...before, ...(after || []), signStep, ask], make({})],
    });
  const remote = (more) =>
    servers({
      command: "npx",
      args: ["-y", "mcp-remote", url].concat(http && !own ? "--allow-http" : [], more ? ["--header", "Authorization:${AUTH_HEADER}", "--no-oauth"] : []),
      ...(more ? { env: { AUTH_HEADER: bearer } } : {}),
    });
  // the key stays outside the JSON
  const curl = (to, heads, body) =>
    [
      `export RANK_BY_DATA_KEY="${key}"`,
      "",
      `curl ${to} \\`,
      ...["Content-Type: application/json", ...heads].map((h) => `  -H "${h}" \\`),
      `  -d '${J(body).replace("$KEY", `'"$RANK_BY_DATA_KEY"'`)}'`,
    ].join("\n");
  const question = "List my sites in Rank by Data.",
    pyHead = `{"Authorization": f"Bearer {os.environ['RANK_BY_DATA_KEY']}"}`;

  const MAIN = [
    {
      id: "claude",
      name: "Claude (web, desktop, mobile)",
      cloud: 1,
      note: "Free accounts can have one custom connector. On Team and Enterprise an owner adds it and everyone shares it.",
      ...fields(
        [`Open ${a("claude.ai/customize/connectors")}, press ${b("+ Add")}, then ${b("Add custom connector")}.`, `Paste this address and press ${b("Continue")}.`],
        `Under ${b("Sign-in method")} choose ${b("API key")} and paste your key. Under ${b("Send as")} choose ${b("Authorization: Bearer")}. Press ${b("Add")}.`,
        `Under ${b("Sign-in method")} choose ${b("OAuth")}, press ${b("Add")} and sign in.`,
        [`In a chat, press ${b("+")}, open ${b("Connectors")} and turn on Rank by Data.`, ask],
      ),
    },
    {
      id: "chatgpt",
      name: "ChatGPT on the web",
      cloud: 1,
      note: "For ChatGPT Business, Enterprise and Edu. You add it on the web, not on a phone.",
      soon: "The ChatGPT desktop app takes a key: pick Codex and ChatGPT desktop.",
      sign: [
        [
          `Open ${a("chatgpt.com/plugins")}, press the plus button and choose ${b("Add custom MCP server")}.`,
          `Type the name ${c("rank-by-data")} and paste this address under ${b("Connection")}.`,
          `Choose ${b("OAuth")}, tick ${b("I understand and want to continue")}, then press ${b("Create as a plugin")}.`,
          "Review the tools, install the plugin and sign in to Rank by Data.",
          `In a new chat, type ${c("@")} and pick Rank by Data.`,
        ],
        url,
      ],
    },
    {
      id: "claude-code",
      name: "Claude Code",
      key: [
        [`${run} Add ${c("--scope user")} to use it in every project.`, `Start Claude Code. ${ask}`],
        `claude mcp add --transport http rank-by-data ${url} --header "Authorization: ${bearer}"`,
      ],
      sign: [
        ["Run these in a terminal and sign in when the browser opens.", `Start Claude Code. ${ask}`],
        `claude mcp add --transport http rank-by-data ${url}\nclaude mcp login rank-by-data`,
      ],
    },
    {
      id: "grok-build",
      name: "Grok Build (was Cursor)",
      note: `Cloud Agents do not read this file. Set them up at ${a("cursor.com/agents")}.`,
      ...config(file("~/.cursor/mcp.json", "mcpServers"), (more) => servers({ url, ...more }), "Sign in if it asks.", [`Open ${b("Customize")} in the sidebar and turn the server on.`]),
    },
    {
      id: "codex",
      name: "Codex and ChatGPT desktop",
      note: "The ChatGPT desktop app, Codex in the terminal and the editor extension share one file. ChatGPT on the web does not read it.",
      key: [
        [`Open ${c("~/.codex/config.toml")}. Make the file if it is not there.`, "Add this at the end.", "Quit the app and open it again.", ask],
        `[mcp_servers.rank-by-data]\nurl = "${url}"\nhttp_headers = { "Authorization" = "${bearer}" }`,
      ],
      sign: [
        ["Run these in a terminal and sign in when the browser opens.", "Quit the app and open it again.", ask],
        `codex mcp add rank-by-data --url ${url}\ncodex mcp login rank-by-data`,
      ],
    },
    {
      id: "gemini",
      name: "Gemini app",
      cloud: 1,
      note: "For personal Google Accounts, age 18 or over, in the US, in English, with History on. You add it on the web.",
      soon: "Google Antigravity takes a key.",
      sign: [
        [
          `Open ${a("gemini.google.com")}, then ${b("Settings")}, ${b("Connected Apps")}. If it is not there, open ${b("Personal Intelligence")} first.`,
          `Under Custom apps, choose ${b("Add a custom app")}.`,
          `Paste this address and press ${b("Next")}.`,
          "Sign in to Rank by Data.",
          `In a chat, type ${c("@")} and pick it.`,
        ],
        url,
      ],
    },
    {
      id: "vscode",
      name: "VS Code (GitHub Copilot)",
      note: "Copilot CLI uses the same file. A company policy can block it.",
      ...config(file("~/.copilot/mcp-config.json", "mcpServers"), (more) => servers({ type: "http", url, ...more, tools: ["*"] }), `In the server's actions, choose ${b("Authenticate")}.`),
    },
    {
      id: "perplexity",
      name: "Perplexity",
      cloud: 1,
      note: "Perplexity says custom servers can be limited to Pro, Max or Enterprise. In an organisation, an admin may have to add it.",
      ...fields(
        [`Open ${b("Plugins")} in the sidebar, then ${b("Add custom")}, ${b("Add MCP connector")}, ${b("Remote")}.`, nameIt],
        `Under ${b("Advanced")}, set Authentication to ${b("API Key")} and paste your key. Set Transport to ${b("Streamable HTTP")}.`,
        `Under ${b("Advanced")}, set Authentication to ${b("OAuth")} and Transport to ${b("Streamable HTTP")}.`,
        [`Tick the box and press ${b("Add as plugin")}. If you see ${b("Connect")}, press it and sign in.`, ask],
      ),
    },
    {
      id: "n8n",
      name: "n8n",
      note: "The address box may be called SSE Endpoint. If you see a choice of transport, pick HTTP Streamable.",
      ...fields(
        [`Add an ${b("AI Agent")} node and attach an ${b("MCP Client Tool")} node.`, "Paste this address in the endpoint box."],
        `Set ${b("Authentication")} to ${b("Bearer")} and add your key as a credential.`,
        `Set ${b("Authentication")} to ${b("OAuth2")} and sign in.`,
        [`Set ${b("Tools to Include")} to All, or pick the ones you need.`],
      ),
    },
  ];

  const CHAT = [
    {
      id: "grok",
      name: "Grok",
      cloud: 1,
      note: `Grok's help pages do not say if it takes a key${signIn ? "" : ". If it only offers sign-in, it will not work yet"}. On Business and Enterprise an admin adds it first.`,
      key: [
        [
          `Open ${a("grok.com/connectors")}, press ${b("New Connector")}, then ${b("Custom")}.`,
          "Paste this address.",
          `If it asks for a key, paste yours.${signIn ? " If it asks you to sign in, do that." : ""}`,
          `In a new chat, ask: "Use Rank by Data to list my sites."`,
        ],
        url,
      ],
    },
    {
      id: "mistral-vibe",
      name: "Mistral Vibe (was Le Chat)",
      cloud: 1,
      note: `Only the administrator can add it. On Free, Pro and Max that is the account owner. If it refuses the name, use ${c("rankbydata")}.`,
      ...fields(
        [`On the Connectors page, press ${b("+ Add Connector")} and open ${b("Custom MCP Connector")}.`, nameIt],
        `Press ${b("Connect")}. When it asks, paste your key as an HTTP Bearer Token.`,
        `Press ${b("Connect")} and sign in.`,
        [ask],
      ),
    },
    {
      id: "manus",
      name: "Manus",
      cloud: 1,
      note: "Manus shows only the name and the address in this form, and does not say where the key goes.",
      key: [
        [
          `Open ${b("Connectors")}, press ${b("Create")}, then ${b("Add MCP by URL")}.`,
          nameIt,
          `If it asks for a login, paste your key as a bearer token. Press ${b("Save")}.`,
          ask,
        ],
        url,
      ],
    },
    {
      id: "m365-copilot",
      name: "Microsoft 365 Copilot",
      cloud: 1,
      never: "Microsoft 365 Copilot asks for a client ID and secret, and Rank by Data does not have those. Microsoft Copilot Studio takes a key.",
    },
    {
      id: "copilot-studio",
      name: "Microsoft Copilot Studio",
      cloud: 1,
      note: `These steps are for the classic builder. In the new one, open ${b("Build")}, ${b("Tools")}, press ${b("Add")} next to the search bar, then ${b("Model Context Protocol (MCP)")}. Microsoft does not say if ${c("Bearer")} goes before the key. If this does not connect, try the key alone.`,
      key: [
        [
          `Open your agent, then ${b("Tools")}, ${b("Add a tool")}, ${b("New tool")}, ${b("Model Context Protocol")}.`,
          `Type the name ${c("rank-by-data")}, a description and the address below.`,
          `Choose ${b("API key")}, type ${b("Header")}, and fill in the header below.`,
          `Press ${b("Create")}, make the connection and add it to the agent.`,
        ],
        `Server URL:   ${url}\nHeader name:  Authorization\nHeader value: ${bearer}`,
      ],
      sign: [
        [
          `Open your agent, then ${b("Tools")}, ${b("Add a tool")}, ${b("New tool")}, ${b("Model Context Protocol")}.`,
          `Type the name ${c("rank-by-data")} and a description, and paste this address.`,
          `Choose ${b("OAuth 2.0")}, then ${b("Dynamic discovery")}.`,
          `Press ${b("Create")}, sign in and add it to the agent.`,
        ],
        url,
      ],
    },
    {
      id: "lm-studio",
      name: "LM Studio",
      note: "Needs version 0.3.17 or later. A Read only key has fewer tools, which helps small models.",
      key: [
        [
          `Open the ${b("Program")} tab in the right sidebar.`,
          `Choose ${b("Install")}, then ${b("Edit mcp.json")}.`,
          addTo("mcpServers"),
          ask,
        ],
        servers({ url, headers }),
      ],
    },
  ];

  const CODING = [
    {
      id: "antigravity",
      name: "Google Antigravity",
      note: "Replaces Gemini CLI for personal Google Accounts.",
      key: [[...file("~/.gemini/config/mcp_config.json", "mcpServers"), ask], servers({ serverUrl: url, headers })],
      sign: [
        [
          `Open ${b("Plugins")}, ${b("Installed")}, ${b("MCP Servers")}, ${b("Add MCP Server (+)")}, then ${b("+ Custom")}.`,
          `Paste this address, press ${b("Continue")} and type the name ${c("rank-by-data")}.`,
          `Leave the OAuth client on ${b("Automatic")} and press ${b("Add")}.`,
          `Press ${b("Authenticate")}, copy the code from the browser, paste it and press ${b("Submit")}.`,
          ask,
        ],
        url,
      ],
    },
    {
      id: "copilot-cli",
      name: "GitHub Copilot CLI",
      note: "A company allowlist can block it.",
      key: [[run, ask], `copilot mcp add --transport http --header "Authorization: ${bearer}" rank-by-data ${url}`],
      sign: [[run, `Start Copilot, type ${c("/mcp auth rank-by-data")} and sign in.`, ask], `copilot mcp add --transport http rank-by-data ${url}`],
    },
    {
      id: "devin",
      name: "Devin Desktop (was Windsurf)",
      note: "Devin CLI uses the same file. Devin describes the key only for the CLI, so it may not work in the desktop app.",
      ...config(
        file("~/.config/devin/mcp_config.json", "mcpServers", "%APPDATA%\\devin\\mcp_config.json"),
        (more) => servers({ url, transport: "http", ...more }),
        `Press ${b("Authenticate")} and sign in.`,
        [`In the Agents window, open ${b("Customize")}, ${b("MCPs")} and press refresh.`],
      ),
    },
    {
      id: "cline",
      name: "Cline",
      key: [
        [
          `In the Cline panel, click the ${b("MCP Servers")} icon.`,
          `Open ${b("Configure")}, then ${b("Configure MCP Servers")}.`,
          addTo("mcpServers"),
          ask,
        ],
        servers({ type: "streamableHttp", url, headers, disabled: false, autoApprove: [] }),
      ],
      sign: [[run, `Run ${c("cline mcp")} and choose ${b("Authorize OAuth")}.`, ask], `cline mcp add rank-by-data ${url} --transport http --yes`],
    },
    {
      id: "kilo",
      name: "Kilo Code",
      ...config(file("~/.config/kilo/kilo.jsonc", "mcp"), (more) => J({ mcp: named({ type: "remote", url, ...more, enabled: true }) }), "Click the notification that appears and sign in."),
    },
    {
      id: "zed",
      name: "Zed",
      ...config(["Open Zed's settings file.", addTo("context_servers")], (more) => J({ context_servers: named({ url, ...more }) }), "Sign in when Zed asks."),
    },
    {
      id: "junie",
      name: "JetBrains Junie",
      ...config(file("~/.junie/mcp/mcp.json", "mcpServers"), (more) => servers({ url, ...more }), `Type ${c("/mcp")}, select the server and choose ${b("Authorize")}.`),
    },
    {
      id: "jetbrains-ai",
      name: "JetBrains Air (replaces AI Assistant)",
      note: "Part of JetBrains editors from version 2026.3. In 2026.2 you add it as a plugin.",
      ...config(
        [
          `Open ${b("Settings")}, ${b("AI")}, ${b("Air")}, ${b("MCP Servers")} and press ${b("Edit MCPs")}.`,
          addTo("mcpServers"),
          `Reload the list in Settings, press ${b("OK")} and start a new session.`,
        ],
        (more) => servers({ url, ...more }),
        `Press ${b("Sign in")} on the server's card.`,
      ),
    },
    {
      id: "opencode",
      name: "OpenCode",
      note: `For version 2. Older versions put servers straight under ${c("mcp")}.`,
      ...config(
        ["Open your OpenCode config file.", `Add this. If the file already has ${c("mcp")}, add only the ${c("rank-by-data")} part to its ${c("servers")}.`],
        (more) => J({ $schema: "https://opencode.ai/config.json", mcp: { servers: named({ type: "remote", url, ...(more.headers ? { oauth: false } : {}), ...more }) } }),
        `Run ${c("opencode mcp auth rank-by-data")} and sign in.`,
      ),
    },
    {
      id: "goose",
      name: "Goose",
      key: [
        [...file("~/.config/goose/config.yaml", "extensions", "%APPDATA%\\Block\\goose\\config\\config.yaml"), ask],
        `extensions:\n  rank-by-data:\n    type: streamable_http\n    name: rank-by-data\n    enabled: true\n    uri: "${url}"\n    headers:\n      Authorization: "${bearer}"\n    timeout: 300`,
      ],
      sign: [
        [`In Goose Desktop, open ${b("Extensions")}, then ${b("Add custom extension")}.`, `Choose Streamable HTTP. ${nameIt}`, `Press ${b("Add Extension")} and sign in when it asks.`, ask],
        url,
      ],
    },
    {
      id: "kiro",
      name: "Kiro",
      ...config(["Turn on MCP in Kiro's settings.", ...file("~/.kiro/settings/mcp.json", "mcpServers")], (more) => servers({ url, ...more }), "Sign in when Kiro opens the page."),
    },
    {
      id: "amp",
      name: "Amp",
      key: [[...file("~/.config/amp/settings.json", "amp.mcpServers"), ask], J({ "amp.mcpServers": named({ url, headers }) })],
      sign: [[run, "Start Amp and sign in when the page opens.", ask], `amp mcp add rank-by-data ${url}`],
    },
    {
      id: "warp",
      name: "Warp",
      ...config(
        [`Open ${b("Settings")}, ${b("Agents")}, ${b("MCP servers")} and press ${b("+ Add")}.`, "Paste this and save."],
        (more) => servers({ url, ...more }),
        "Sign in when the browser opens.",
      ),
    },
    {
      id: "droid",
      name: "Factory Droid",
      note: "A company policy can block it.",
      key: [[run, ask], `droid mcp add rank-by-data ${url} --type http --header "Authorization: ${bearer}" --no-oauth`],
      sign: [["Run these in a terminal and sign in.", ask], `droid mcp add rank-by-data ${url} --type http\ndroid mcp auth`],
    },
    {
      id: "grok-build-cli",
      name: "Grok Build in the terminal",
      key: [[run, ask], `grok mcp add --transport http rank-by-data ${url} --header "Authorization: ${bearer}"`],
      sign: [[run, `Start Grok Build and sign in when the browser opens. ${ask}`], `grok mcp add --transport http rank-by-data ${url}`],
    },
    {
      id: "gemini-cli",
      name: "Gemini CLI",
      note: "For enterprise customers. Personal Google Accounts now use Google Antigravity.",
      key: [[run, ask], `gemini mcp add --transport http -s user --header "Authorization: ${bearer}" rank-by-data ${url}`],
      sign: [[run, `Start Gemini CLI, type ${c("/mcp auth rank-by-data")} and sign in.`, ask], `gemini mcp add --transport http -s user rank-by-data ${url}`],
    },
    {
      id: "vibe-code",
      name: "Mistral Vibe Code",
      note: `${c("RANK_BY_DATA_KEY")} must be set each time you start it, so keep the first line in your shell profile.`,
      key: [["Run these in a terminal.", ask], `export RANK_BY_DATA_KEY="${key}"\nvibe mcp add rank-by-data --url ${url} --api-key-env RANK_BY_DATA_KEY`],
      sign: [[`${run} Sign in when the browser opens.`, ask], `vibe mcp add rank-by-data --url ${url}`],
    },
    {
      id: "deepseek-harness",
      name: "DeepSeek Harness",
      key: [
        [
          setKey,
          `Add this to ${c("~/.dsh/cordis.patch.yml")}, or ${c("%USERPROFILE%\\.dsh\\cordis.patch.yml")} on Windows. Make the file if it is not there.`,
          "Restart the harness in the same terminal.",
          ask,
        ],
        `- insert:\n    - id: mcp-rank-by-data\n      name: '@deepseek-ai/dsh-mcp-client'\n      config:\n        serverName: rank-by-data\n        transport: streamable-http\n        url: ${url}\n        headers:\n          Authorization: !!js '\`Bearer \${process.env.RANK_BY_DATA_KEY}\`'`,
      ],
    },
  ];

  const AUTOMATION = [
    {
      id: "zapier",
      name: "Zapier",
      cloud: 1,
      note: "Zapier's MCP Client is in beta.",
      ...fields(
        [
          `Open ${a("zapier.com/app/assets/connections/apps")} and press ${b("+ Add connection")}.`,
          `Choose ${b("MCP Client")}, then ${b("Add connection")}.`,
          `Paste this address and choose ${b("Streamable HTTP")}.`,
        ],
        `Set OAuth to ${b("No")}, paste your key in ${b("Bearer Token")} and press ${b("Yes, Continue to MCP Client")}.`,
        `Set OAuth to ${b("Yes")}, press ${b("Yes, Continue to MCP Client")} and sign in.`,
        [`In a Zap, use the action ${b("Run Tool")}.`],
      ),
    },
    {
      id: "make",
      name: "Make",
      cloud: 1,
      note: "Make's MCP Client is in open beta.",
      ...fields(
        [
          `Add the ${b("MCP Client")} module to a scenario and press ${b("Create a connection")}.`,
          `In ${b("MCP Server")}, choose ${b("+ New MCP Server")} and paste this address in ${b("URL")}.`,
        ],
        `Paste your key in ${b("API Key / Access token")} and press ${b("Save")}.`,
        `Leave ${b("API Key / Access token")} empty, press ${b("Save")} and sign in when it asks.`,
        [`Run the ${b("Call a tool")} module once to check it.`],
      ),
    },
    {
      id: "openclaw",
      name: "OpenClaw",
      key: [
        [
          `In the Control UI, open ${b("Settings")}, ${b("MCP")}, ${b("Add server")}. Choose Streamable HTTP and paste the address.`,
          "Open the config editor and add the headers, so it looks like this.",
          `Run ${c("openclaw mcp doctor rank-by-data --probe")} to check it.`,
        ],
        J({ mcp: { servers: named({ url, transport: "streamable-http", headers }) } }),
      ],
      sign: [
        ["Run these in a terminal and sign in when the browser opens.", `Run ${c("openclaw mcp doctor rank-by-data --probe")} to check it.`],
        `openclaw mcp set rank-by-data '${JSON.stringify({ url, transport: "streamable-http", auth: "oauth" })}'\nopenclaw mcp login rank-by-data`,
      ],
    },
  ];

  const CODE = [
    {
      id: "openai-api",
      name: "OpenAI API",
      cloud: 1,
      key: [
        [`Set ${c("OPENAI_API_KEY")} to your OpenAI key.`, "Run this in a terminal.", `Approve tool calls when it asks. With a Read only key you can add ${c('"require_approval": "never"')}.`],
        curl("https://api.openai.com/v1/responses", ["Authorization: Bearer $OPENAI_API_KEY"], {
          model: "gpt-6.3-astra",
          input: question,
          tools: [{ type: "mcp", server_label: "rank-by-data", server_url: url, headers: { Authorization: "Bearer $KEY" } }],
        }),
      ],
    },
    {
      id: "openai-agents",
      name: "OpenAI Agents SDK",
      key: [
        [`Install the SDK and set ${c("OPENAI_API_KEY")}.`, setKey, "Save this as a Python file and run it in the same terminal."],
        `import asyncio
import os

from agents import Agent, Runner
from agents.mcp import MCPServerStreamableHttp


async def main() -> None:
    async with MCPServerStreamableHttp(
        name="rank-by-data",
        params={
            "url": "${url}",
            "headers": ${pyHead},
            "timeout": 15,
        },
        client_session_timeout_seconds=30,
        cache_tools_list=True,
    ) as server:
        agent = Agent(name="Assistant", mcp_servers=[server])
        result = await Runner.run(agent, "${question}")
        print(result.final_output)


asyncio.run(main())`,
      ],
    },
    {
      id: "claude-api",
      name: "Claude API",
      cloud: 1,
      note: `Anthropic describes ${c("authorization_token")} as an OAuth token and does not say if a key works in it.`,
      key: [
        [`Set ${c("ANTHROPIC_API_KEY")} to your Claude API key.`, "Run this in a terminal."],
        curl("https://api.anthropic.com/v1/messages", ["X-API-Key: $ANTHROPIC_API_KEY", "anthropic-version: 2026-10-21", "anthropic-beta: mcp-client-2025-11-20"], {
          model: "claude-opus-5-6",
          max_tokens: 1000,
          messages: [{ role: "user", content: question }],
          mcp_servers: [{ type: "url", url, name: "rank-by-data", authorization_token: "$KEY" }],
          tools: [{ type: "mcp_toolset", mcp_server_name: "rank-by-data" }],
        }),
      ],
    },
    {
      id: "claude-agent-sdk",
      name: "Claude Agent SDK",
      key: [
        ["Install the SDK.", setKey, "Save this as a Python file and run it in the same terminal."],
        `import asyncio
import os

from claude_agent_sdk import ClaudeAgentOptions, query

options = ClaudeAgentOptions(
    mcp_servers={
        "rank-by-data": {
            "type": "http",
            "url": "${url}",
            "headers": ${pyHead},
        }
    },
    allowed_tools=["mcp__rank-by-data__*"],
)


async def main() -> None:
    async for message in query(prompt="${question}", options=options):
        print(message)


asyncio.run(main())`,
      ],
    },
    {
      id: "gemini-api",
      name: "Gemini API",
      cloud: 1,
      note: `Gemini does not want a hyphen in the name, so it is ${c("rank_by_data")} here.`,
      key: [
        [`Set ${c("GEMINI_API_KEY")} to your Gemini key.`, "Run this in a terminal."],
        curl("https://generativelanguage.googleapis.com/v1beta/interactions", ["x-goog-api-key: $GEMINI_API_KEY"], {
          model: "gemini-helium",
          input: question,
          tools: [{ type: "mcp_server", name: "rank_by_data", url, headers: { Authorization: "Bearer $KEY" } }],
        }),
      ],
    },
    {
      id: "google-adk",
      name: "Google ADK",
      key: [
        [`Run ${c('pip install "google-adk[mcp]"')}.`, setKey, `Put this in your agent file and run ${c("adk web")} in the same terminal.`],
        `import os

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams

root_agent = LlmAgent(
    model="gemini-flash-latest",
    name="seo_agent",
    instruction="Answer SEO questions with the Rank by Data tools.",
    tools=[
        McpToolset(
            connection_params=StreamableHTTPConnectionParams(
                url="${url}",
                headers=${pyHead},
            )
        )
    ],
)`,
      ],
    },
    {
      id: "langchain",
      name: "LangChain",
      note: `Needs ${c("langchain[mcp]")} 1.4.0 or later. It is in beta.`,
      key: [
        [`Run ${c('pip install "langchain[mcp]>=1.4.0"')}.`, setKey, `Run this in the same terminal, then pass ${c("tools")} to your agent.`],
        `import asyncio
import os

from fastmcp.client import Client
from langchain.mcp import MCPAdapter


async def main() -> None:
    client = Client("${url}", auth=os.environ["RANK_BY_DATA_KEY"])
    async with MCPAdapter(client) as adapter:
        tools = await adapter.list_tools()
        print([tool.name for tool in tools])


asyncio.run(main())`,
      ],
      sign: [
        [`Run ${c('pip install "langchain[mcp]>=1.4.0"')}.`, `Run this and sign in when the browser opens, then pass ${c("tools")} to your agent.`],
        `import asyncio

from fastmcp.client import Client
from langchain.mcp import MCPAdapter


async def main() -> None:
    client = Client("${url}", auth="oauth")
    async with MCPAdapter(client) as adapter:
        tools = await adapter.list_tools()
        print([tool.name for tool in tools])


asyncio.run(main())`,
      ],
    },
    {
      id: "crewai",
      name: "CrewAI",
      key: [
        [`Run ${c("uv add mcp")} in your CrewAI project.`, setKey, "Add the server to your agent like this and run the crew in the same terminal."],
        `import os

from crewai import Agent
from crewai.mcp import MCPServerHTTP

analyst = Agent(
    role="SEO analyst",
    goal="Answer questions about my sites",
    backstory="Uses Rank by Data for search figures",
    mcps=[
        MCPServerHTTP(
            url="${url}",
            headers=${pyHead},
            streamable=True,
            cache_tools_list=True,
        )
    ],
)`,
      ],
    },
  ];

  const desktop = `For the Claude desktop app the file is ${c("~/Library/Application Support/Claude/claude_desktop_config.json")} on a Mac and ${c("%APPDATA%\\Claude\\claude_desktop_config.json")} on Windows.`,
    before = ["Install Node.js 18 or later.", "Open your app's MCP config file.", addTo("mcpServers")];
  const OTHER = [
    {
      id: "other",
      name: "Any other app",
      note: `This runs mcp-remote on your computer and needs Node.js 22 or later. ${desktop}`,
      key: [[...before, "Quit the app fully and open it again.", ask], remote(1)],
      sign: [[...before, "Quit the app fully, open it again and sign in when the browser opens.", ask], remote()],
    },
  ];

  const finish = (x) => {
    const only = !x.key,
      ways = [];
    if (x.key) ways.push({ id: "key", label: "With a key", steps: (newKey ? [] : ["Make a key and copy it."]).concat(x.key[0]), code: x.key[1] });
    if (x.sign && signIn) ways.push({ id: "sign", label: "Sign in", steps: x.sign[0], code: x.sign[1] });
    return {
      id: x.id,
      name: x.name + (ways.length ? "" : x.never ? " (cannot connect)" : " (needs sign-in)"),
      ways,
      notes: [
        x.never || "",
        only && !x.never && !signIn ? `${x.name} only connects by signing in to Rank by Data, and that is not set up on this server. ${x.soon}` : "",
        x.note || "",
        x.cloud && http && ways.length ? "This app runs online, so it cannot reach an address on your own computer. It needs a public https address." : "",
      ].filter(Boolean),
    };
  };
  return [
    ["", MAIN],
    ["Chat", CHAT],
    ["Coding", CODING],
    ["Automation", AUTOMATION],
    ["Code", CODE],
    ["Anything else", OTHER],
  ].map(([title, apps]) => ({ title, apps: apps.map(finish) }));
};
