# Phase 2 (Media Stream) troubleshooting

## Stream WebSocket never connects

**Symptom:** Calls end in a few seconds with the bot saying "We are sorry" / "Goodbye". Webhook log shows `Voice: stream TwiML for test_id=...` but **never** `Stream: WebSocket client connected to /stream`. Transfer and full menu never happen.

**Cause:** Twilio is not successfully connecting to the Media Stream WebSocket at `wss://<BASE_URL>/stream`. Our app returns TwiML with that URL; Twilio tries to open a WebSocket; the connection never reaches our server (or fails before upgrade).

### Ngrok free tier (e.g. `*.ngrok-free.dev`)

On the free tier, ngrok can show an **interstitial / “visit site” page** for requests that don’t look like a browser. Twilio’s WebSocket upgrade request is **server-to-server** and does not send the header that skips this page. Ngrok may respond with that HTML page (200 OK) instead of forwarding the WebSocket upgrade (101 Switching Protocols), so the stream never establishes.

**Options:**

1. **Use a tunnel that doesn’t intercept:** e.g. ngrok **paid** (reserved domain), or another tunnel (e.g. cloudflared, localtunnel) that does not inject a browser warning for non-browser clients.
2. **Verify in ngrok dashboard:** Check if your plan or tunnel has an option to disable the browser warning or allow WebSocket upgrades from non-browser clients.
3. **Confirm from logs:** If you see `Voice: stream TwiML ... -> Twilio will connect to wss://...` but never `Stream: WebSocket client connected to /stream`, the failure is between Twilio and your app (typically the tunnel).

### Check BASE_URL

In `.env`, `BASE_URL` must be your **public** tunnel URL (e.g. `https://your-subdomain.ngrok-free.app` or `https://xxx.ngrok.io`). It must be reachable from the internet (Twilio’s servers). Do not use `http://localhost:5000`.

### Quick test

From another machine or a WebSocket test tool, try opening:

`wss://<your-BASE_URL-host>/stream?test_id=call_transfer2&case_index=0`

If that connection is blocked or returns HTML instead of a WebSocket upgrade, the same will happen for Twilio.
