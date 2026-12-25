# Connect Google: what to set up in Google Cloud

You need this only when other people sign in with their own Google account. For your own sites a service account key is
enough, see the README. Put your own address in place of `rank.example.com` and your own name in place of `Rank by Data`.

Checked against Google's help pages on 2026-12-24. Links are at the end.

Google wants separate projects for testing and for real use. Make two:

| Project | Used on | Redirect address |
| --- | --- | --- |
| Rank by Data test | your computer | `http://127.0.0.1:8000/settings/connections/google/callback/` |
| Rank by Data | rank.example.com/dashboard | `https://rank.example.com/dashboard/settings/connections/google/callback/` |

Keep the `http://127.0.0.1` address out of the live project. Google can hold back some scopes from projects that have addresses without https.

Do steps 1 to 6 once per project. Step 7 is only for the live project.

## 1. Create the project

1. Open https://console.cloud.google.com/projectcreate
2. Name it as in the table and press Create.
3. Check the project picker at the top shows the new project before each step below.

## 2. Turn on the three APIs

Open each link and press Enable:

1. Google Search Console API: https://console.cloud.google.com/apis/library/searchconsole.googleapis.com
2. Google Analytics Data API: https://console.cloud.google.com/apis/library/analyticsdata.googleapis.com
3. Google Analytics Admin API: https://console.cloud.google.com/apis/library/analyticsadmin.googleapis.com

Without the Admin API people can add sites, but Analytics is never matched to them.

## 3. Register the app

1. Open https://console.cloud.google.com/auth/overview and press Get started.
2. App name: `Rank by Data`. Support email: an address you read.
3. Audience: External.
4. Contact email: an address you read. Google sends its verification questions there.
5. Accept the user data policy and create.

## 4. Fill in branding

Open https://console.cloud.google.com/auth/branding

1. Logo: square, 120 by 120 pixels, under 1 MB, JPG, PNG or BMP.
2. Home page: a public page on your website that says what the app does
3. Privacy policy: the page on your website
4. Terms: the page on your website
5. Authorised domains: `example.com`.
6. Save.

The test project can skip the logo and the links.

## 5. Add the scopes

Open https://console.cloud.google.com/auth/scopes and press Add or remove scopes. Tick these, or paste them under Manually add scopes, then press Update and Save:

```
openid
https://www.googleapis.com/auth/userinfo.email
https://www.googleapis.com/auth/webmasters.readonly
https://www.googleapis.com/auth/analytics.readonly
```

They must match what the app asks for. If they differ, people see the unverified app warning. The page shows which ones Google counts as sensitive. Expect to need verification for the Search Console and Analytics ones.

## 6. Create the client, then add your test users

1. Open https://console.cloud.google.com/auth/clients and press Create client.
2. Application type: Web application. Name: `Rank by Data web`.
3. Leave Authorised JavaScript origins empty.
4. Authorised redirect URIs: paste the address from the table. It has to match exactly, with the slash at the end.
5. Press Create and copy the client ID and the client secret. Google shows the secret only once.
6. Open https://console.cloud.google.com/auth/audience and add each Google account you will test with under Test users (up to 100).

Changes to redirect addresses can take from 5 minutes to a few hours.

Put these in the `.env` file next to `manage.py` and restart the app. On a server made with `deploy/setup.sh` that file is `/etc/rank-by-data/app.env`.

```
GOOGLE_OAUTH_CLIENT_ID=
GOOGLE_OAUTH_CLIENT_SECRET=
SITE_URL=https://rank.example.com
APP_PREFIX=/dashboard
CREDENTIALS_KEY=
```

- `SITE_URL` is only the domain. The app adds `/dashboard` from `APP_PREFIX`, so with the path in both, Google sends people to `/dashboard/dashboard/` and they see a 404.
- On your computer leave `SITE_URL` and `APP_PREFIX` empty and set `DEBUG=1`. Open the app at `http://127.0.0.1:8000`, not `localhost`, or Google answers `redirect_uri_mismatch`.
- `CREDENTIALS_KEY` encrypts the saved Google access. Without it the app uses `SECRET_KEY`, and changing `SECRET_KEY` later would cut off everyone. Make one with:
  `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
- Never commit these values.

While the project is in Testing, Google ends each person's access after 7 days. The app then shows Needs connecting again. That is expected until you publish.

## 7. Publish and get verified (live project)

Until Google verifies the app, people see an unverified app warning and only 100 people in total can connect, for the life of the project.

That comes from Analytics. Search Console alone needs no approval. Set `GOOGLE_ASK_ANALYTICS=0` until Google says yes: people are then asked only for Search Console, without the warning and without using up the 100. Admins are still asked for both, so you can record the video.

To offer Analytics before Google says yes, set `GOOGLE_ASK_ANALYTICS=1` and `GOOGLE_ANALYTICS_PLACES=90`. The first 90 people who approve it get Analytics and see Google's warning first. Everybody after that is asked only for Search Console, so nobody is locked out at 100. Leave 10 free: people you tested with count too, and Google never gives a place back. The Audience page in Google Cloud shows how many are used.
When Google approves, take both lines out and restart. Everybody else then sees "Approve Analytics" on their Google account.

1. Verify `example.com` in Search Console with a Google account that is an Owner or Editor of the project: https://search.google.com/search-console
2. On the Audience page press Publish app.
3. On the Branding page press Verify branding. It usually takes a few minutes. When it says Ready to publish, press Publish branding within 7 days.
4. Open https://console.cloud.google.com/auth/verification and send the request for the scopes.

Google says the scope review can take up to 10 days. Its unverified apps page warns it can take months in some cases, so start early.

What Google asks for:

- **Home page.** Public, on your own verified domain, says what Rank by Data does, links to the privacy policy, and is not only a login page.
- **Privacy policy.** On the same domain and linked from the home page. The address must be the same one you gave on the Branding page. It has to say what Google data you read, why, how you store it, who you share it with and how to delete it.
- **AI in the privacy policy.** Google only allows passing this data on for a feature the user can see and has agreed to. If Search Console or Analytics data goes to an AI provider, say so and name it.
- **A reason for each scope.** Google also wants to know why a narrower one is not enough. Drafts you can edit:
  - Search Console: "Rank by Data shows people the clicks, impressions, positions, queries and pages of the sites they pick, and keeps a daily history. We use `webmasters.readonly` because we only read. There is no narrower scope for search performance data."
  - Analytics: "Rank by Data shows visits, key events and revenue next to search data for the same pages. We use `analytics.readonly` to list the user's properties, match them to their sites and read reports. We change nothing. There is no narrower scope for this."
- **Demo video.** On YouTube, set to Unlisted, with Google's page in English. Show, in this order:
  1. The home page, then logging in to the app.
  2. Account, Connections, Connect Google.
  3. Google's page with the app name, both permissions, and the address bar where the client ID can be read.
  4. Picking sites.
  5. A page with Search Console data and a page with Analytics data.
  6. Disconnect.

Changing the app name, or adding a redirect address or a scope after this, can mean going through verification again.

## If something goes wrong

| What you see | Why |
| --- | --- |
| "Connecting Google is not set up on this server" | The client ID, the secret or `SITE_URL` is missing, or the app was not restarted |
| Google says `redirect_uri_mismatch` | The address in the client is not exactly the one in the table |
| Google says access blocked, app is being tested | That Google account is not under Test users |
| "Search Console: Access was refused" | The Search Console API is not enabled in the project |
| "Analytics: Access was refused" | The Analytics Admin API is not enabled in the project |
| Everyone needs connecting again | `CREDENTIALS_KEY`, `SECRET_KEY` or the Google client was changed |

The app log has the error code from Google, for example `invalid_client`. It never has tokens in it.

## Google's pages

- Web server sign-in: https://developers.google.com/identity/protocols/oauth2/web-server
- When access ends: https://developers.google.com/identity/protocols/oauth2#expiration
- Clients: https://support.google.com/cloud/answer/15549257
- Branding: https://support.google.com/cloud/answer/15549049
- Audience and test users: https://support.google.com/cloud/answer/15549945
- Scopes: https://support.google.com/cloud/answer/15549135
- Verification rules: https://support.google.com/cloud/answer/13464321
- Verification steps for sensitive scopes: https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification
- Demo video: https://support.google.com/cloud/answer/13804565
- Unverified apps: https://support.google.com/cloud/answer/7454865
- Separate projects: https://developers.google.com/identity/protocols/oauth2/policies
