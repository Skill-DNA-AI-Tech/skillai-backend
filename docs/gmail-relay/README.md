# Gmail HTTPS relay for Render Free

Render Free blocks direct SMTP ports 25, 465, and 587. This small Google Apps Script web app sends mail through the `team.lcoding@gmail.com` Gmail account over HTTPS instead.

## Deploy

1. Sign in to [script.google.com](https://script.google.com) using `team.lcoding@gmail.com`.
2. Create a new project and replace its code with `Code.gs` from this directory.
3. Open **Project Settings → Script Properties** and add:
   - Property: `RELAY_SECRET`
   - Value: a new long random secret. Do not commit or share it.
4. Click **Deploy → New deployment**.
5. Select **Web app**.
6. Set **Execute as** to **Me**.
7. Set **Who has access** to **Anyone**.
8. Authorize Gmail access when Google asks.
9. Copy the deployed web-app URL ending in `/exec`.

## Render variables

Add these variables to the backend service. The secret value must be exactly the same private value used in Apps Script:

```text
GMAIL_RELAY_URL=https://script.google.com/macros/s/<deployment-id>/exec
GMAIL_RELAY_SECRET=<same-private-random-secret>
GMAIL_RELAY_TIMEOUT_SECONDS=15
```

The backend uses the HTTPS relay whenever both relay variables are present. If they are absent, it keeps using the existing SMTP implementation.

Do not put the relay secret in Git, frontend code, browser storage, or logs. Do not send the secret in chat.
