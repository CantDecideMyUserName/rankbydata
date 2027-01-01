# Rank by Data

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/)
[![Self-hosted](https://img.shields.io/badge/self--hosted-yes-brightgreen.svg)](#run-it-with-docker)

I built this for my own websites. It puts Google Search Console, Bing, Google Analytics and Microsoft Clarity
on one screen, keeps every day of data, and tells you which pages and keywords to work on first.

[Website](https://rankbydata.com) · [Run it yourself](https://rankbydata.com/how-to-run-yourself) · [Settings and jobs](docs/configure.md) · [MCP server](docs/mcp.md) · [Discussions](https://github.com/CantDecideMyUserName/rankbydata/discussions)

![The Performance screen: Search Console, Bing, Analytics and Clarity on one page, with the queries and pages that moved](docs/img/dashboard.png)

**Why is it free?** Building is cheap now and it isn't the moat anymore.

**So what's your moat?** I am the moat. Whatever feature they come up with next, I can make it better than them.
Mega spawn, super spawn, go brrr.

**Why is it open source?** Because I wanted to.

**Do I have to pay?** No. Run it on your own server and it costs you nothing. If you don't want to run a server,
use mine at [rankbydata.com](https://rankbydata.com).

**How do I run it myself?** Every step, with screenshots and the commands to paste:
[rankbydata.com/how-to-run-yourself](https://rankbydata.com/how-to-run-yourself)

## What it does

- Search Console history that stays after Google's 16 months, with up to 50,000 rows in a report
- Striking distance, content decay, keyword cannibalization and CTR reports
- Rank tracking, topic clusters and page groups
- A score from 0 to 100 for each site, against its own best
- Two filters side by side on one chart
- Redirects: the numbers of an old address count under the new one
- AI in Discover: clicks and impressions by page and country
- Visits from AI assistants, by assistant and by page, next to your search data
- AI bots: which crawlers read your pages, checked against the addresses each company publishes, and what your server answered
- Bing, Google Analytics and Clarity numbers next to Google's
- Index checks, gained and lost internal links, competitor page changes and email alerts
- Read-only report links for clients
- An MCP server, so your AI apps can answer questions from your own data

## Run it on your computer

You need Python 3.12. Copy the code with the green Code button on GitHub, then run this inside its folder:

```
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
echo "DEBUG=1" > .env
echo "SECRET_KEY=$(openssl rand -hex 32)" >> .env
echo "CREDENTIALS_KEY=$(openssl rand -base64 32 | tr '+/' '-_')" >> .env
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver
```

Open http://127.0.0.1:8000 and log in with the account you just made. It uses SQLite until you give it a PostgreSQL database.
Later, `manage.py copy_sqlite <file>` copies everything from SQLite into PostgreSQL.
`CREDENTIALS_KEY` locks the Google, Bing, Clarity and AI keys you save. Keep a copy of `.env`, because saved keys can't be read without it.

To see your own data:

1. In Google Cloud, make a service account and download its JSON key. Add its email address to your site in Search Console,
   and in Google Analytics if you use it.
2. In the app, open Account, Connections, press Upload key and choose the file. Then press Add sites and tick your sites.
   The last 16 months are imported.
3. Bing and Clarity keys go in the same place. AI keys go under Account, AI.

The same steps with a screenshot of each are at
[rankbydata.com](https://rankbydata.com/how-to-run-yourself).

New data comes in when you open a site, or with `.venv/bin/python manage.py sync`.

If other people will sign in with their own Google or Bing accounts, set up [a Google app](docs/google-oauth-setup.md) and
[a Bing app](docs/bing-oauth-setup.md) as well. [A Cloudflare app](docs/cloudflare-oauth-setup.md) lets them connect
Cloudflare by logging in.

## Run it with Docker

You need Docker with Compose.

```
git clone https://github.com/CantDecideMyUserName/rankbydata.git
cd rankbydata
docker compose up -d --build --wait
docker compose exec app python manage.py createsuperuser
```

Open http://localhost:8000 and log in with the account you just made. PostgreSQL and all timed jobs are included, so new data
comes in by itself. To see your own data, follow the three steps above.

To open it at your own address, make a file `.env` next to `compose.yaml` and run `docker compose up -d`:

```
SITE_URL=https://rank.example.com
TRUST_PROXY=nginx
```

Then send that address to port 8000 from your web server, with the headers `X-Forwarded-Proto` and `X-Forwarded-For`. At home without https,
use `SITE_URL=http://192.168.1.20:8000` and `BIND=0.0.0.0` with your computer's address. The other settings are in
[docs/configure.md](docs/configure.md).

To get a new version:

```
git pull
docker compose up -d --build --wait
```

How to back it up is in [docs/configure.md](docs/configure.md#8-docker).

## Run it on a server

`deploy/` sets up one empty Ubuntu 24.04 server with PostgreSQL and nginx. Point your address and the same address with
`www.` in front to the server, then run this as root:

```
apt-get update && apt-get install -y git nano
git clone https://github.com/CantDecideMyUserName/rankbydata.git /root/rank-by-data
mkdir -p /etc/rank-by-data
cp /root/rank-by-data/deploy/settings.example.env /etc/rank-by-data/settings.env
nano /etc/rank-by-data/settings.env
/root/rank-by-data/deploy/setup.sh
rbd-manage createsuperuser
```

In `settings.env` fill in `DOMAIN` (your address), `REPO_URL` (the address you cloned from) and `CERT_EMAIL` (your email).
Then open `https://` and your address, and log in. Keep a copy of `/etc/rank-by-data/app.env`.

If other websites already run on the server, also set `SHARED_SERVER=1` and a free `DB_PORT`. The setup then leaves them alone.

The guide above has the same steps with more explanation. The app's own settings are in
[docs/configure.md](docs/configure.md).

You make the accounts yourself with `createsuperuser` or in the app's user list. There is no limit on accounts or sites.

To get a new version later, run this as root. If something goes wrong, the old version stays live:

```
runuser -u rankbydata -- /srv/rank-by-data/current/deploy/deploy.sh
```

## Tests

```
.venv/bin/python manage.py test --parallel 4
```

## Licence

[MIT](LICENSE). Do whatever the hell you want with it. Use it, change it, sell it. Just keep the licence file with the code.
The Rank by Data name and logo are not part of that, so please give your version its own.

Other people's work in here is listed in [THIRD_PARTY.md](THIRD_PARTY.md).
