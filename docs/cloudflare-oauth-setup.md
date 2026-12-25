# Connect Cloudflare

This turns on the button **Connect with Cloudflare** on the AI bots page. Without these keys the app asks for a Cloudflare token instead.

1. Log in to Cloudflare as an administrator of your account. Open Manage Account, OAuth clients, and press Create client.
2. Client name: any name. Response type: `Code`. Grant type: `Authorization Code, Refresh Token`.
3. Token authentication method: `Client Secret POST`.
4. Redirect URL, with the slash at the end: `https://rank.example.com/dashboard/settings/connections/cloudflare/callback/`. Press Enter to add it.
5. Client URL: `https://rank.example.com`. Press Continue.
6. Pick two scopes: **Zone, Read** under DNS & Zones and **Zone Analytics, Read** under Analytics & Logs. Press Continue, leave both
   required and press Create client.
7. Copy the client ID and secret. Cloudflare shows the secret only once. Put both in the `.env` file next to `manage.py`, then restart the app:

```
CLOUDFLARE_OAUTH_CLIENT_ID=
CLOUDFLARE_OAUTH_CLIENT_SECRET=
```

On a server made with `deploy/setup.sh` that file is `/etc/rank-by-data/app.env`.
`SITE_URL` is only the domain and `APP_PREFIX` is `/dashboard`, or Cloudflare refuses the redirect address.

To try it on your own computer, make a second client with the address the app has there, such as
`http://127.0.0.1:8000/settings/connections/cloudflare/callback/`.

## Let other people use it

A new client is private: only members of your own Cloudflare account can log in with it. For everyone else, make it public:

1. Add a logo to the client.
2. Add the TXT record Cloudflare shows to the DNS of your domain, and wait until the domain is verified.
3. Open the menu of the client, press Change Visibility and pick public. This cannot be undone, and the domain cannot be changed later.

The app can only read. Each site has its own login, which is stored encrypted and renews itself. Disconnect ends it at Cloudflare too.

Cloudflare's guide: https://developers.cloudflare.com/fundamentals/oauth/create-an-oauth-client/
