# What to set up on the server

These parts are switched off until you set them. The page of each part names the settings that are missing.

All settings go in the `.env` file next to `manage.py` (the app reads it on start, the timers too).
On a server made with `deploy/setup.sh` that file is `/etc/rank-by-data/app.env`.
Restart the app after a change: `systemctl restart rank-by-data-web`.

## 1. Public address (share links, MCP, links in emails)

```
SITE_URL=https://rank.example.com
ALLOWED_HOSTS=rank.example.com
CSRF_TRUSTED_ORIGINS=https://rank.example.com
```

- `SITE_URL` is only the domain: no path, no trailing slash. If the app runs under a path, put that in
  `APP_PREFIX` (`/dashboard`). The app adds it to every link.
- Until it is set, share links are off in production (`DEBUG=0`) and emails show paths as plain text.
  Locally (`DEBUG=1`) links use the computer's own address.
- The MCP address is `SITE_URL`, then `APP_PREFIX`, then `/mcp/` (`/mcp` works too).
- Sign-in for AI apps needs `SITE_URL` and the `/.well-known/oauth-...` addresses at the root of the domain sent to
  the app. `deploy/nginx/rank-by-data.conf` does this. For another web server see `docs/mcp.md`.
- `MCP_ORIGINS` (comma list) names the websites that may call the MCP server from a browser. The default is the
  ChatGPT and Claude sites.

## 2. Email (drop alerts, page change emails, weekly indexing report, test email)

```
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_HOST_USER=alerts@example.com
EMAIL_HOST_PASSWORD=...
EMAIL_USE_TLS=1
DEFAULT_FROM_EMAIL=Rank by Data <alerts@example.com>
```

- For port 465 use `EMAIL_USE_SSL=1` instead of TLS.
- Email counts as set up only when both `EMAIL_HOST` and `DEFAULT_FROM_EMAIL` are set. Until then nothing
  is sent, the commands print "Email is not set up. Nothing sent." and alerts still show in
  Alerts.
- `REPORTS_FROM_EMAIL` is the address client reports come from. The client sees it, so use one without the
  name of the app. Empty: the address in `DEFAULT_FROM_EMAIL`.
- `REPORT_MAILS_A_DAY` is how many client report emails the whole server sends in one day (UTC), 1000 when left
  out. The sites of one owner send 60 a day at most. Test emails count too. Reports over a limit go out the next
  day, for up to 5 days.
- Each person adds their own address in Alerts. Use "Send a test" there to check the account.
- Page alerts show in the dashboard for everyone who can open a site whose own pages are checked. Each person can
  switch that off per site in Alerts. It needs no email settings.
- Page change emails are off until a person switches them on per site in Alerts. An own site sends right after its
  check, competitors once a day from `check_alerts`. A failed send is tried again for 7 days.

## 3. AI: Ask AI, AI Setup and competitor sorting

```
DEEPSEEK_API_KEY=sk-...
AI_HOST_NAME=Name of the company that gets the data
```

- Optional: `DEEPSEEK_BASE_URL` (default `https://api.deepseek.com`), `DEEPSEEK_MODEL` (default
  `deepseek-flash`). Any host with the OpenAI chat format and tool calling works.
- `PRIVACY_URL` is the address of your privacy page, shown where people agree to AI. Empty: no link.
- `AI_HOST_NAME` is the company name people agree to before their data is sent there. It must name the company
  that really gets the data. Empty works for `api.deepseek.com` only (DeepSeek). For any other host the free questions
  stay off for users until it is set. A new name asks everyone again.
- `ASK_FREE_QUESTIONS` (default 20): Ask AI answers per user on the server key, in total. After that they
  add their own AI key. Admins are not counted.
- `AI_SETUP_DAILY` (default 20): AI Setup runs per user a day on the server key, over all their sites. One run
  makes up to 4 AI calls. The day starts at 00:00 UTC. With `0` they need their own AI key, which has no limit.
  Admins are not counted.
- `AI_TRIAGE_DAILY` (default 40): AI requests per user a day to sort competitor changes on the server key. After
  that new changes stay unsorted. Same day, same exceptions.
- `ASK_MAX_RUNNING` (default 2): answers written at the same time. Each one holds a web thread, so keep it below
  `WEB_THREADS`.
- `ASK_FAKE=1` with `DEBUG=1`: made-up answers for trying the page. No key is used.
- Without the key, admins see "AI is not set up" and users are asked for their own key.

### Speed page

```
CRUX_API_KEY=AIza...
```

One free Google key for the whole server. Google Cloud console: turn on "Chrome UX Report API", then Credentials, Create API key,
limit the key to that API and to the server's IP address. Google allows 150 questions a minute for each Google Cloud project,
`check_speed` stays at 120. A site is checked when somebody clicks Get data on its Speed page, never by itself. Without the key the Speed page says that the numbers are not switched on.

### AI mentions page

No server setting. Each user adds their own keys on the page (OpenAI, Gemini, Claude, Perplexity), and the key saved for
Ask AI is used too. The server's own AI key is never used here, and only the question and the country are sent.

- `ask_ai_answers` asks what is due: `--site example.com` for one site, `--now` also asks what is not due yet,
  `--read-again` looks for the site's names in the stored answers and calls nobody,
  `--read-tone` only reads the tone of answers that have none.
- Reading the tone (good, neutral or bad) is a switch on the page, off at first. It takes one more call, without web search,
  for each answer that names the site.
- Every user sets a monthly number of calls. The command stops there.
- ChatGPT, Claude and Perplexity are asked with web search. Gemini is asked without Google Search: the Gemini API terms do not
  allow storing or counting those results.
- The page is about assistants. Google's own AI Overviews and AI Mode are not part of it.

### Data keys (your own SEO tools)

Nothing to set for most tools: each user adds their own key in Account, Data keys.

- `DATAKEYS_CONSENT=seranking`: switches on a tool whose terms ask for written permission before
  its data goes into a paid product. More than one is separated by commas. See `datakeys/PROVIDERS.md`.
- `DATAKEYS_FAKE=1` with `DEBUG=1`: adds a "Test tool" with made-up numbers for trying the pages.

## 4. Timers

`deploy/setup.sh` fills in the units from `deploy/systemd/` and turns them on.

| Timer | Runs (UTC) | Command |
|---|---|---|
| `rank-by-data-sync` | every 6 hours from 02:30 | `manage.py sync` |
| `rank-by-data-competitors` | daily 04:30 | `manage.py check_competitors` |
| `rank-by-data-audit` | twice an hour, only sites with a newer page check | `manage.py audit_sites` |
| `rank-by-data-backup` | daily 03:30 | `deploy/backup.sh` |
| `rank-by-data-alerts` | daily 06:00 | `manage.py check_alerts` |
| `rank-by-data-indexing` | daily 08:30, after Google's midnight Pacific reset | `manage.py inspect_urls` |
| `rank-by-data-speed` | daily 07:00, only clicks on Get data that were not done yet | `manage.py check_speed` |
| `rank-by-data-mentions` | daily 09:30, each question every day, week or month | `manage.py ask_ai_answers` |
| `rank-by-data-weekly` | Mondays 01:30 | `manage.py send_weekly_indexing` |
| `rank-by-data-reports` | hourly 05:20 to 20:20 | `manage.py send_reports` |
| `rank-by-data-data` | every hour at :20 | `manage.py data_jobs` |
| `rank-by-data-channels` | every 2 minutes | `manage.py send_webhooks` |
| `rank-by-data-cleanup` | every hour at :20 | `manage.py account_cleanup` |
| `rank-by-data-indexnow` | every 10 minutes | `manage.py send_indexnow` |
| `rank-by-data-bots` | daily 01:10 | `manage.py read_bots` |
| `rank-by-data-uptime` | every 15 minutes, each site every 4 hours | `manage.py watch_sites` |

With nothing set up they run, find nothing to do or nothing to send, and exit 0.

`check_competitors` also tests the links of every own site, up to 15 minutes per site (`COMPETITORS_LINK_SECONDS`
in `config/settings.py`, default 900). What is left waits for the next day. Sites run one after another, and the
service stops after 12 hours. `sync` also fetches the Google update list.

`send_indexnow` tells Bing and others about new, changed and removed pages, only for sites where it was turned on on the
Indexing page. `INDEXNOW_URL` is where it sends: empty sends nothing, which is also what `DEBUG=1` does by default.
Pages that are hidden from search engines, passing errors and the same small edit on many pages are not sent. A page goes
out once a day at most.

`read_bots` counts the visits of AI and search bots for sites with a Cloudflare token on the AI bots page, and reads the
address lists that the bot companies publish. A log file that a user sends is counted while it arrives, up to 50 MB:
`deploy/nginx/rank-by-data.conf` lets that size in for this one address only.

`watch_sites` opens the home page of each watched site every 4 hours. Each run takes a sixteenth of the sites, so they are
not all opened at once. When a site does not answer, the same run waits 4 minutes and looks again. After that second bad
check the site counts as down and the email goes out. While it is down it is opened every 15 minutes, and once an hour
after the first day. An outage shorter than 4 hours can be missed. When nothing answers at all, it first makes sure that
this server itself has a connection. Without one, nothing is counted and no email goes out.
The certificate is read once a day. Domain dates come from the public registries, once a week for each domain and once a
day in the last 45 days. If you use cron instead of the timer, keep the 15 minutes: that is what sets the pace of the
"back" emails.

Index checks are off for every site until you turn them on in Indexing. One URL check
took about 7 seconds in testing, and the indexing timer stops after 20 hours, so keep the total daily
checks across all sites under about 10,000, or raise `TimeoutStartSec` in `rank-by-data-indexing.service`.
Sites run in domain order.

## 5. Web server

- gunicorn `--timeout 120`: refreshing sitemaps on the Indexing page reads sitemaps inside the request, one per
  second.
- Share tokens are in the URL path (`/share/<token>/`), and anyone with a link can ask for reports.
  `deploy/nginx/rank-by-data.conf` keeps them out of the log and limits the requests. With another web server,
  do both there.
  Share links only read stored and cached data, never live Google calls, so a busy link cannot use up
  the service account's Search Console quota.
- `/mcp/` answers plain JSON, no streaming, so it needs no special proxy settings.

## 6. Chrome extension

```
EXTENSION_IDS=the 32 letters of the extension's ID
```

- The server answers a browser only when it is this extension that asks. Until the ID is here, the extension
  can only read, and only on `http://127.0.0.1`.
- Open `chrome://extensions`, turn on Developer mode, press Load unpacked and choose the `extension` folder.
  The ID is shown there. Separate several with commas.
- Type the address of your app in the extension's settings, for example `https://rank.example.com/dashboard`.
  It starts with `http://127.0.0.1:8000`.
- Limits per key: 60 requests a minute and 2,000 a day.

## 7. Daily numbers in files

```
HISTORY_DIR=/srv/rank-by-data/shared/history
```

- The numbers per day or week from Google, Bing, Analytics and Clarity are in compressed files there. Empty: in the database,
  that is the default on your own computer.
- Do not fill it in on an app that has numbers already. On a server run `history.sh on` or `off`. On
  your own computer stop the app, set it and run `manage.py move_history`, or `manage.py move_history --back` and empty it.
- `HISTORY_MEMORY` (default 400MB) and `HISTORY_THREADS` (default 2) are what each copy of the app may use to read them.

## 8. Docker

- Settings go in a file `.env` next to `compose.yaml`. Run `docker compose up -d` after a change.
- One container runs the app and every timer from section 4 except the backup. `docker compose logs -f app` shows what they do.
  A job that was missed while the computer was off runs once at the next start.
- `BIND` (default `127.0.0.1`) and `PORT` (default `8000`) are the address and port on your computer. `WEB_WORKERS` (2) and
  `WEB_THREADS` (16) are for busier apps.
- The first start makes `SECRET_KEY` and `CREDENTIALS_KEY` and keeps them in the `data` volume, in `/data/app.env`. Saved Google, Bing
  and AI keys can't be read without that file.
- `docker compose down` keeps your data. `docker compose down -v` deletes it.

Save everything into two files:

```
docker compose stop app
docker compose exec -T db pg_dump -U rank_by_data -Fc rank_by_data > database.dump
docker compose run --rm -T --no-deps app tar -C /data -cf - . > data.tar
docker compose start app
```

Put them back, also on another computer. This replaces what is there:

```
docker compose up -d --build --wait
docker compose stop app
docker compose exec -T db pg_restore -U rank_by_data -d rank_by_data --clean --if-exists < database.dump
docker compose run --rm -T --no-deps app tar -C /data -xf - < data.tar
docker compose up -d --wait
```
