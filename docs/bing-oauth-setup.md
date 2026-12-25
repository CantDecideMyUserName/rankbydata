# Connect Bing

Without these keys the app asks for a Bing API key instead.

1. Sign in to https://www.bing.com/webmasters.
2. Open Settings, API access, OAuth Client, and press Add. An account can have three.
3. Name: any name. Redirect address on your own domain, with the slash at the end:
   `https://rank.example.com/dashboard/settings/connections/bing/callback/`
4. Put the client ID and secret in the `.env` file next to `manage.py`, then restart the app:

```
BING_OAUTH_CLIENT_ID=
BING_OAUTH_CLIENT_SECRET=
```

On a server made with `deploy/setup.sh` that file is `/etc/rank-by-data/app.env`.
`SITE_URL` is only the domain and `APP_PREFIX` is `/dashboard`, or Bing refuses the redirect address.

The app asks for `webmaster.read` only, so it cannot change anything in a Bing account. Each person has one Bing
connection: connecting an account replaces a saved key, and saving a key replaces the account.

Bing's guide: https://learn.microsoft.com/en-us/bingwebmaster/oauth2
