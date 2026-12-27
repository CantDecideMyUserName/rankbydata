# Rank by Data MCP server

Rank by Data has its own MCP server, so AI apps can read your
Search Console, Bing, GA4 and indexing data and, with the right key, do everything the web app does.
A normal account gets 137 tools. The admin of a self-hosted copy gets all 165.

## Address and keys

- Address: `<SITE_URL><APP_PREFIX>/mcp/`, for example `https://rank.example.com/dashboard/mcp/`. `/mcp` without the slash works too.
- Locally (`DEBUG=1`, no `SITE_URL`) it is this computer's address, for example `http://127.0.0.1:8000/mcp/`.
  Cloud apps (Claude connectors, ChatGPT, Perplexity, Zapier) cannot reach that; they need the public address.
- Key: make one in Account, Keys for AI apps. It looks like `rtk_` and 43 more characters. It is shown once,
  stored only as a sha256 hash, and works for every site you can open, or only the sites you pick. Revoke it on
  the same page; apps using it stop working right away.
- Everyone can make keys, up to 20. You see only your own keys and your own calls (kept 30 days).
- A key never does more than its owner. When the owner is disabled, closes the account or loses a site, the key
  loses it at once.
- Limits: 60 calls a minute and 10,000 a day, for all keys of one person together (`MCP_PER_MINUTE`, `MCP_PER_DAY`). Over that the answer is HTTP
  429 with `Retry-After`.
- Each key has a level, picked when you make it and changeable later:
  - Read only: every report, setting and list. 54 tools.
  - Read and change: also everything a user can change on a site. 142 tools.
  - Full admin: also users, Google, Bing and Clarity access, site sources, syncs, background jobs and API keys. 165 tools.
    Admins only.
- Users who are not admins get the tools listed in `tracker/mcp/member.py`. A new tool stays hidden from them until it is added
  there. For any other tool they get the same answer as for a tool that does not exist.
- A key limited to some sites cannot call tools that change things for the whole account, such as portfolios.
- An app only sees the tools its key's level can call. A lower key calling a higher tool by name gets one line:
  "This key can only read. Make a key with Read and change in Account, Keys for AI apps." or "This needs a Full
  admin key. Make one in Account, Keys for AI apps."
- Every request sends the key as `Authorization: Bearer rtk_...`. Cookies are ignored. A missing, wrong or
  revoked key gets HTTP 401 with `WWW-Authenticate: Bearer` and the address of the sign-in details (see below).

## Sign in from an app (OAuth)

Apps that cannot send a key, such as ChatGPT and Claude on the web, only need the address. They open a Rank by
Data page where you log in, choose Read only or Read and change, and choose all or some sites. Full admin is
never offered there, also not to admins. Needs `SITE_URL`.

A connected app is a row in the same list as the keys: same levels, site limits, call limits, call log and
Revoke button, and it counts towards the 20. Its level can be changed later, but never to Full admin.

How it works for an app, following the MCP authorization spec:

| Step | Address under the app | What it does |
|---|---|---|
| Find | `/.well-known/oauth-protected-resource<path>` | RFC 9728. Named in the 401 of `/mcp/` and `/mcp`. `resource` is the exact address asked for. |
| Find | `/.well-known/oauth-authorization-server<path>` | RFC 8414. The issuer is `<SITE_URL><APP_PREFIX>`. |
| Register | `oauth/register/` | RFC 7591, public clients only. Or the client id is an https address with the app's details (client ID metadata document). |
| Ask | `oauth/authorize/` | The page for the user. PKCE with S256 only. `iss` is in the answer. |
| Swap | `oauth/token/` | `authorization_code` and `refresh_token`. |
| End | `oauth/revoke/` | RFC 7009. A refresh token ends the connection, an access token only itself. |

- The well-known addresses are at the root of the domain, outside `APP_PREFIX`. `deploy/nginx` sends exactly those
  to the app and `config/wsgi.py` maps them. With another web server, send `/.well-known/oauth-protected-resource`,
  `/.well-known/oauth-protected-resource<APP_PREFIX>/mcp/`, the same without the last slash,
  `/.well-known/oauth-authorization-server` and `/.well-known/oauth-authorization-server<APP_PREFIX>` to it.
- Return addresses must be https, or http on `localhost`, `127.0.0.1` or `[::1]`. They must match exactly. Only the
  port of a local address may differ. Other schemes, such as `cursor://`, are left out at registration.
- Codes work once and for 2 minutes. Access tokens (`rta_`) last 1 hour. Refresh tokens (`rtr_`) last 60 days and
  change each time. All are random text, stored as sha256 hashes. Using a code twice ends the
  connection. So does using a refresh token again more than 30 seconds after it was swapped. Inside those 30
  seconds the app gets a new pair, because apps retry when an answer is lost.
- Scopes are `read`, `change` and `offline_access`. They never decide the level. The user's choice does, and the
  token answer says what was given. A refresh token is always given; `offline_access` is there because ChatGPT looks
  for it.
- A bad request is shown on a page with a link back to the app. It is never followed automatically, so the page
  cannot be used to send people to another site.
- The details of an app that uses an https address as its id are read from the server: https only, no private
  addresses, no redirects, 10 KB and 6 seconds at most, and kept for 5 minutes to a day.
- Limits: 30 registrations in 10 minutes and 300 token calls a minute per network, 20 detail reads in 10 minutes per
  user. `account_cleanup --hourly` deletes apps never used for 30 days and ends connections whose tokens ran out.
- Apps with a client ID and secret made by hand (Microsoft 365 Copilot) are not supported.
- ChatGPT and Claude call these addresses from their own servers, so there are no CORS headers. A firewall or
  Cloudflare rule must let those servers through.

## Connecting an app

Account, Keys for AI apps has the steps for each app, with the real address, and with your new key filled in right
after you make it. The steps and snippets are in `dash/static/dash/pages/ai_apps.js`.

Three ways to connect:

- With a key in a form, for example Claude, Perplexity, n8n, Zapier and Make. Claude's custom connector screen takes a
  key: under Sign-in method choose API key, and under Send as choose Authorization: Bearer.
- With a key in a command or a config file, for example Claude Code, Codex, Grok Build (was Cursor), VS Code,
  Antigravity and Devin Desktop (was Windsurf).
- By signing in (OAuth), see "Sign in from an app". ChatGPT on the web and the Gemini app only connect this way. The
  ChatGPT desktop app takes a key. The web apps need a public https address.

The config formats differ, so do not copy one app's block into another:

| App | File | Block |
|---|---|---|
| Grok Build (was Cursor) | `~/.cursor/mcp.json` | `mcpServers`, `url` |
| VS Code and Copilot CLI | `~/.copilot/mcp-config.json` | `mcpServers`, `type: "http"`, `tools` |
| Codex and ChatGPT desktop | `~/.codex/config.toml` | TOML, `[mcp_servers.rank-by-data]` |
| Antigravity | `~/.gemini/config/mcp_config.json` | `mcpServers`, `serverUrl` |
| Gemini CLI | `~/.gemini/settings.json` | `mcpServers`, `httpUrl` |
| Devin Desktop (was Windsurf) | `~/.config/devin/mcp_config.json` | `mcpServers`, `transport: "http"` |
| Zed | Zed's settings file | `context_servers` |
| Goose | `~/.config/goose/config.yaml` | YAML, `extensions`, `uri` |

### Claude Code

```
claude mcp add --transport http rank-by-data https://rank.example.com/dashboard/mcp/ --header "Authorization: Bearer rtk_your_key"
```

Add `--scope user` to use it in every project (the default scope is the current project only). Check it with
`claude mcp list`, or `/mcp` inside a session. Then ask, for example: "Which content groups on
example.com lost clicks in the last 28 days?"

To remove it: `claude mcp remove rank-by-data`.

### Apps that only run local servers

`mcp-remote` runs on your computer and passes requests on. It needs Node.js 18 or later. It is also the way to use the
Claude desktop app with an address on your own computer, which its connector screen cannot reach.

```json
{
  "mcpServers": {
    "rank-by-data": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://rank.example.com/dashboard/mcp/", "--header", "Authorization:${AUTH_HEADER}", "--no-oauth"],
      "env": {"AUTH_HEADER": "Bearer rtk_your_key"}
    }
  }
}
```

For the Claude desktop app the file is `~/Library/Application Support/Claude/claude_desktop_config.json` on a Mac and
`%APPDATA%\Claude\claude_desktop_config.json` on Windows. Quit and reopen the app after saving.

The key sits in `env` because some systems split arguments on spaces. For a plain `http://` address that is not
`localhost` or `127.0.0.1`, add `"--allow-http"` to `args`.

## Tools

Read tools (the API's caching and limits apply, see below):

| Tool | What it returns |
|---|---|
| `get_sites` | Sites with the sources each has (Google, Bing, GA4), favourite, index checks on. `priority_only` lists favourites. A social profile also has `social_profile`, `platform` and its handle as `name`. Every answer about one says the same, and tools that read or check a website answer "This works for websites, not for social profiles." |
| `get_search_traffic` | Totals with the comparison period, grouped by `none`, `date`, `query`, `page`, `country`, `device`, `content_group` or `topic_cluster`. `branded`: `all`, `branded`, `non_branded`, or `split` for branded vs non-branded totals. `include_ga4` joins GA4 sessions, engaged sessions and key events on date or page. |
| `list_queries`, `list_pages` | Query or page rows with `sort`, `search`, `limit` (up to 1,000) and `offset`. |
| `get_discover_traffic` | Google Discover by `date`, `page` or `content_group`. `ai_only` gives only the AI features inside Discover. |
| `get_site_timeline` | One timeline of notes, Google updates, content changes and pages that gained or lost internal links, each with its before and after test (`test`, the same number of days before and after, 56 by default). Notes and changes of your own pages also have `by_month`, the answer of Results by month (the 28 days before with each 28 days after). The two cover different days and can differ. `kinds` picks `notes`, `updates`, `content_changes`, `internal_links`. |
| `get_index_totals` | Index coverage by Google's state, index %, pages at risk (not crawled for 90 days or more). |
| `list_index_status` | Per page coverage, verdict, last crawl, rich results; filter by `url` or `status` (a status, `not_indexed` or `pending`). |
| `get_site_scores` | Score from 0 to 100 and trend (`growing`, `steady`, `falling`) of every site, lowest first. With `domain` also the four lengths of time behind it. |
| `get_site_setup` | Brand summary, branded keywords, content groups, topic clusters, whether priorities are set. |
| `list_sections`, `list_topics` | Items with their rules and how many pages or queries match. |
| `get_portfolios` | Your portfolios, shared ones, and site migrations. |
| `get_portfolio_report` | Totals for a portfolio or migration (`kind`), combined or one row per site, up to 20 sites. |
| `get_opportunities` | Striking distance, cannibalization, content decay, CTR below benchmark, and this week's action plan. `reports` picks some, `limit` sets rows per report. |

Write tools (need a Read and change key):

| Tool | What it does |
|---|---|
| `create_note`, `update_note`, `delete_note` | Notes on the chart, for all pages, some pages (`pages`) or a section (`group_id`). |
| `create_section`, `update_section`, `delete_section` | Sections: groups of pages. `rules` are `{"field": "page", "op": "contains", "value": "/blog/"}`; ops are contains, not_contains, equals, not_equals, regex, not_regex, any, not_any. |
| `create_topic`, `update_topic`, `delete_topic` | Topics: groups of queries, same rules with `field` `query`. |
| `add_portfolio`, `add_to_portfolio`, `take_from_portfolio`, `remove_portfolio` | Portfolios, or a migration with `kind: "migration"`, `from_domain`, `to_domain`. Only the owner can change one. |
| `start_ai_setup`, `rank_groups_with_ai` | Start AI setup. The result waits in Topics for you to review and apply. Without `DEEPSEEK_API_KEY` they answer "AI is not set up". |

Common arguments: `domain` (from `get_sites`), `range` (`7d`, `28d`, `lw`, `lm`, `lq`, `3m`, `6m`, `12m`, `16m`
and the other Google tab presets) or `start` and `end` (`YYYY-MM-DD`), `compare` (`prev`, `yoy`, `pm`, `off`),
`filters` as Google tab filter strings (`query:contains:trail`, `page:equals:https://example.com/a`,
`country:include:gbr`, `device:include:MOBILE`, `brand:only`, `cluster:3`, `group:2`, `priority`, `pos:top10`).
Image, news and video search types are not supported.

Problems with a call (unknown site, bad filter, bad rule, read-only key, AI not set up) come back as a tool
result with `isError: true` and one line of text the AI can act on.

More read tools: `get_report` (any Google, Bing or GA4 tab section), `get_comparison`, `get_clarity_report`, `get_sites_overview`,
`get_opportunity_report` (full rows with paging), `get_indexing_report`, `list_sitemaps`, `list_google_updates`,
`get_site_settings`, `preview_rules`, `list_saved_filters`, `list_alert_events`, `get_email_prefs`, `list_ai_runs`,
`get_ai_run`, `list_setup_sites`, `get_keyword_detail`, `list_tracked_keywords`, `list_keyword_suggestions`,
`list_competitors`, `get_competitor`, `list_competitor_changes`, `get_competitor_change`, `get_competitor_check`,
`list_sync_runs`, `list_tasks`, `list_redirects`.

Site checks (`tracker/mcp/tools_checks.py`):

| Tool | Key | What it does |
|---|---|---|
| `get_site_audit` | Read | Problems on your own pages, worst first, with why, how to fix it and the number of pages. Also what was not checked and which AI bots robots.txt keeps out. `state` is `off`, `waiting` or `ready`. |
| `list_audit_problems` | Read | One row for each problem on a page, with what is on the page now. `kind`, `level`, `show` (`open`, `new`, `fixed`, `ignored`) and `search` pick some. |
| `start_site_audit` | Change | Reads your own pages again now. Your site has to be watched first (`monitor_own_site`). |
| `set_audit_ignored` | Change | Ignores a kind of problem on one page or the whole site, or counts it again. |
| `get_page_speed` | Read | Speed from real Chrome visits for the site and its top pages, slow pages that lose clicks first. `page` gives one page on both devices, `weeks` adds the history. |
| `start_speed_check` | Change | Asks Google for new speed numbers, at most once a day. |
| `get_uptime` | Read | If the site answers, the times it was down, and when its certificate and domain run out. |
| `update_uptime_settings` | Change | Turns the uptime checks on or off, and your own emails about them. |

- They call the pages Site audit, Speed and Site checks of the app (`dash/api/audit.py`, `speed.py`, `uptime.py`), so the
  same access rules and daily limits count.
- `get_site_audit` starts the audit when the pages were read again since the last one, as opening Site audit does. That
  opens no page.

More change tools (Read and change):

| Area | Tools |
|---|---|
| Notes, groups, clusters | `create_notes`, `reorder_sections`, `reorder_topics` |
| Brand, filters, tracking | `update_brand`, `create_saved_filter`, `update_saved_filter`, `delete_saved_filter`, `update_tracking_settings` |
| Redirects | `add_redirects`, `delete_redirects`: old pages count under the page they redirect to |
| Indexing | `inspect_urls`, `update_indexing_settings`, `add_sitemap`, `update_sitemap`, `delete_sitemap`, `validate_sitemap`, `refresh_sitemaps` |
| Action plan | `add_action_item`, `update_action_item`, `delete_action_item` |
| Tasks | `create_task`, `update_task`, `delete_task` |
| Alerts and email | `update_alert_settings`, `run_alert_check`, `update_email_prefs` (your own), `send_test_email` |
| Sharing | `create_share_link`, `delete_share_link` |
| AI setup | `apply_ai_run`, `run_quick_setup`, `set_up_all_sites` |
| Overview | `update_portfolio`, `update_migration`, `set_site_preferences`, `choose_sites`, `rename_site` |
| Keywords | `add_tracked_keywords`, `move_tracked_keywords`, `delete_tracked_keywords`, `set_keyword_volume`, `create_keyword_group`, `update_keyword_group`, `delete_keyword_group`, `accept_keyword_suggestions`, `dismiss_keyword_suggestions` |
| Competitors | `add_competitor`, `update_competitor`, `delete_competitor`, `start_competitor_check`, `monitor_own_site`, `set_change_reviewed`, `add_competitor_exclusion`, `delete_competitor_exclusion` |

AI editor and client reports (`tracker/mcp/tools_write.py`):

| Tool | What it does |
|---|---|
| `list_editor_pages` | Saved drafts, and the pages with the most impressions for queries their text never mentions, last 90 days. |
| `get_editor_page` | What the editor works from, for a `page`, a `draft_id` or a `query` for a new page: title, description, text as HTML, queries with their `missing` words, questions, other pages of the site for the same queries, internal links to add. |
| `create_draft`, `update_draft`, `restore_draft`, `delete_draft` | Drafts. Nothing is published. `update_draft` needs the `rev` you read and is refused when someone saved after that. It keeps the draft as it was as a version, and `restore_draft` puts one back. |
| `list_client_reports` | The reports of a site with their day, `next` send date, people, how the last one went, and `ready_to_send` when one waits for an OK. Addresses only for people who may change the site. |
| `create_client_report`, `update_client_report`, `delete_client_report` | Reports by email every week or month. An update sends only what changes, but `emails` is always the whole list. |
| `send_client_report`, `skip_client_report` | Answer a report that waits for your OK. `period` comes from `ready_to_send`. With `test`, `send_client_report` mails only the owner of the key. |

- These tools never call an AI company. The app that connects does the writing.
- There is no way to send a report at any moment, because the web app has none. A report goes out on its day, or after
  your OK when `ask_first` is on.
- Addresses in `emails` are shown as `[hidden]` in the call log.

AI answers, AI bot visits and live Google positions (`tracker/mcp/tools_visits.py`):

| Tool | Level | What it does |
|---|---|---|
| `get_ai_answers` | Read | What ChatGPT, Gemini, Claude and Perplexity answer to the site's questions. `report`: `summary`, `tone` (sentences about the site), `source` (one other site, with `host`) or `suggestions` (questions from the site's own searches). |
| `get_ai_answer` | Read | One question with the full text and sources of an answer, and the earlier answers. |
| `add_ai_questions`, `delete_ai_question` | Change | Up to 50 questions a site. Deleting one deletes its answers. |
| `run_ai_questions` | Change | Asks now, on the site owner's own AI keys. |
| `update_ai_answers_settings` | Change | On or off, assistants, how often, calls a month, country, names, tone. Only for the owner of the site. |
| `get_ai_bot_visits` | Read | Visits of each AI and search bot, the pages they read and the pages with a problem, from Cloudflare or a server log. |
| `get_live_positions`, `get_live_position` | Read | The last looked up Google position of each tracked keyword, and the top 10 results of one keyword. |
| `start_position_check` | Change | Looks positions up now, on the site owner's own SEO tool key. |
| `update_position_settings` | Change | Country, language, device, number of results and how often. |

- Some SEO tools do not allow their results to go to an AI agent (`ai` in `datakeys/PROVIDERS.md`). Those positions are
  left out, and `notes` says from which tool.
- AI keys, SEO tool keys, the Cloudflare connection and log files are only handled in the app.

Full admin tools:

| Area | Tools |
|---|---|
| Users | `list_users`, `create_user`, `reset_user_password`, `set_user_active`, `set_user_admin`, `share_portfolio` |
| Google, Bing and Clarity access | `list_connections`, `add_google_bot`, `add_bing_key`, `connect_clarity`, `test_connection`, `delete_connection`, `find_my_sites`, `attach_server_sites` |
| Sites, syncs, jobs | `update_site`, `delete_site`, `start_sync`, `run_job` |
| API keys and log | `list_api_keys`, `create_api_key`, `update_api_key`, `revoke_api_key`, `list_audit_log` |

- `create_user` and `reset_user_password` take no password. The server makes one and returns it once.
- `create_api_key` returns the new key once.
- `delete_site` switches the site off at once, then deletes it and everything stored for it in the background
  (`manage.py delete_site`). It is refused while the site is syncing. Portfolios keep their other sites; site
  migrations that use it are deleted.
- `add_google_bot`, `add_bing_key` and `connect_clarity` take the secret. It is never sent back by any tool.
- `start_sync` and `run_job` start in the background and return straight away. A second sync started from MCP,
  or a second run of the same job, is refused while the first is still running. A site and source with an
  unfinished sync is refused too, for 45 minutes, or about 3 hours for a first import. Follow syncs with `list_sync_runs`.

## Confirm step

These change nothing until called again with `confirm: true`. The first answer is
`{"needs_confirm": true, "would": "<what would happen>"}`:
`set_user_active` with `active` false, `set_user_admin` with `admin` false, `delete_connection`,
`update_site` with `active` false, `delete_site`, `start_sync` with `backfill` true, `revoke_api_key`.
`create_client_report` and `update_client_report` when the report is on afterwards, and `send_client_report` without
`test`: the answer names the site, the dates and everyone who gets the email.

Tools that spend credits of the site owner's AI keys or SEO tool key do the same: `run_ai_questions`,
`start_position_check`, and, when it leads to paid calls, `add_ai_questions`, `update_ai_answers_settings` and
`update_position_settings`. The first answer says how many calls or keywords and what they cost. `start_position_check`
also needs `cost`, the number from that first answer, and does not start when the check would cost more.

## Call log

Every call to a Full admin tool is logged before it runs, including refused and previewed calls: who, which
key, the tool, its arguments (secrets and unknown argument names shown as `[hidden]` and `[unknown]`), and the
result. A call that never finished stays as "Did not finish.". The last 20 show on Account, Keys for AI apps,
and `list_audit_log` reads the rest.

## Limits and caching

- Tools call the same code as the web API, as the key's owner: same validation, same one hour cache (a new
  sync starts fresh), same row caps (500 rows a page, 50,000 rows a report).
- Most reports read our stored copy of Search Console. Country or device breakdowns combined with query or page
  filters ask Google live, like the Google tab does, and cover the last 16 months.
- `last_used` on a key is written at most once a minute.

## Protocol

Streamable HTTP, one JSON-RPC message per POST, plain JSON answers, no `Mcp-Session-Id`. Capabilities: tools only.
`GET /mcp/` answers 405. Notifications get 202 with no body.

- 2025-11-25, 2025-06-18, 2025-03-26 and 2024-11-05: `initialize` answers the client's version when it is one of
  these, else 2025-11-25.
- 2026-07-28: no `initialize`. Each request names its version and capabilities in `_meta`, and the
  `MCP-Protocol-Version`, `Mcp-Method` and `Mcp-Name` headers must match the body. `server/discover` lists the
  versions. `subscriptions/listen` is answered and ended at once, because the tool list sends no change notices.
- Errors: -32700 parse, -32600 bad request or batch, -32601 unknown method, -32602 unknown tool or bad params, -32603
  server error (details only in the server log), -32020 headers do not match, -32022 unknown version.
- A request with an `Origin` of another website gets 403. `MCP_ORIGINS` lists the allowed ones, by default the
  ChatGPT and Claude sites. Apps that send no `Origin`, or their own scheme, are not affected.
- Every tool says if it only reads (`readOnlyHint`), replaces or removes something (`destructiveHint`) or reaches the
  public web (`openWorldHint`). `tracker/mcp/hints.py` works them out from the level and the name.

Works with the official TypeScript SDK (`@modelcontextprotocol/sdk` 1.32.1,
`StreamableHTTPClientTransport`): connect, `tools/list`, tool calls and ping.

## Security notes

- Keys are hashed with sha256 and never logged or echoed. The app never puts them in a cache key.
- nginx does not log the `Authorization` header by default. Keep it that way.
- The tools see what the key's owner sees in the app. Revoke a key if a laptop is lost.
- A Full admin key can manage users, credentials and other keys, including making more Full admin keys. Give
  one only to an app you trust and revoke it when you stop using it.
- On the sign-in page the app's name is text the app wrote itself. Check the address it sends you back to.
