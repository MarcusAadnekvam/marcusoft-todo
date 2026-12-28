# AGENTS.md: Todo

Context for AI agents working on this app. [README.md](README.md) covers how to run it, the settings, what each file does and how deploys work. Read it first. This file has the rules, and what is easy to get wrong.

## Rules for agents

- **This repo is public.** Never commit private values: real email addresses, the app's address, the Cloudflare team name or AUD tag, IP addresses, `.env` or a database. Use `me@example.com` and similar in tests and docs.
- **A push to `main` is a deploy.** The server picks it up within an hour, also when only a document changed. Run the tests, and ask Marcus before pushing.
- **Look before you build on commits you didn't make.** A signed commit on top of them deploys them too.
- **Keep it small.** One user, few dependencies, no build step, no framework and no npm. Ask before adding a dependency.
- **Server details are not in this repo.** Ask Marcus if you need them.

## Test

```bash
.venv/bin/pytest -q
```

This takes a few seconds and covers the server: sync, validation and login. **Nothing tests the JavaScript**, so try interface changes in a browser, with a throwaway database:

```bash
.venv/bin/python -m todo_app --local --port 8799 --db "$(mktemp -d)/todo.db"
```

- Restart the app after changing a file in `static/`, then reload the page twice. The first reload still shows the copy stored on the device.
- For changes to `store.js` or `sw.js`, also stop the server, make a change in the app, start it again with the same database, and check that the change is sent.
- The browser pane in the Claude desktop app can't load `sw.js`, so the app doesn't open offline there. Use Chrome to test that.
- The laptop has no Docker. Changes to `Dockerfile` or the `requirements` files are first tried on the server. If that fails, the old version keeps running and nobody is told.

## Security

- **The app runs behind Cloudflare Tunnel and Access** (`TODO_AUTH=cloudflare`). Cloudflare handles the login, and `auth.py` checks its signed token again on every request.
- When the login has expired, Cloudflare answers instead of the app. `store.js` and `/login` handle that. It can't be tried with `--local`.
- `guard` in `main.py` checks every request. Only `/healthz` is open. Don't add other exceptions.
- Keep everything about identity in `auth.py`. If something can't be checked, refuse it. A change there needs tests for what is refused, not only for what is let in.
- Requests that change something need the `X-Todo-App` header, which stops other websites from sending them.
- The content security policy blocks inline scripts, inline styles and everything from other addresses. Change the code, not the policy.
- Show user text with `textContent`, never `innerHTML`.
- Column names in SQL come from `TYPES` in `db.py`, never from the request.

## Sync

Read `db.py` and `store.js` together. They are two halves of the same thing.

- **Send only the fields that changed.** The last change wins per field, so sending a whole item undoes changes from other devices.
- **Never delete rows.** Set `deleted`. Other devices, undo and the shopping suggestions depend on it.
- **`Rejected` makes the device drop the change for good.** Use it only for changes that can never succeed. After any other error, the device keeps the change and tries again.
- **Devices can be behind.** They may run an older version of the app and hold changes made offline. Keep accepting what older versions send: don't rename or remove fields, and don't make a new field required.

### Adding a field

1. Add the column to `SCHEMA` **and** a migration in `init()`. `CREATE TABLE IF NOT EXISTS` doesn't change a table that already exists. Follow how `note` was added.
2. Make the column nullable or give it a default. A failed deploy puts the previous version back on the same database, so that version must still work.
3. Add its check to `TYPES`. If it is true or false, also add it in `_public`.
4. Add its starting value to `blank` in `store.js`, and handle that it is missing. Items already on a device don't get the new field until they change.
5. If it can hold much text, check that `BATCH` changes in `store.js` still fit in `MAX_BODY` in `main.py`. If they don't, the device can never send them, and stops syncing.
6. Test it, including opening a database made by the old version.

## Adding a file to `static/`

- Add it to `FILES` in `sw.js`, or it won't work offline. One wrong name in that list stops the new version from installing on every device.
- A new file type must be added to `TYPES` in `main.py`. Subfolders aren't served.

## What the deploy depends on

Changing any of these also needs a change on the server first:

- `/healthz` answers 200 without a login, and `/` answers 403.
- Port 8765, the database at `/data/todo.db`, and user 1000. Only `/data` and `/tmp` can be written to.
- The build stages `test` and `app` in `Dockerfile`.
- The settings. The server has its own `compose.yaml`, so a new setting must be added there too.

## Style

- The interface, code and comments are in English. The three starting lists have Norwegian names on purpose.
- Comments say why, in plain words. Test names say what should happen.
- It must work on iPhone and in Edge and Chrome, in light and dark mode. Keep buttons at least 44px high and text fields at 16px, or the iPhone zooms in.
- Below 800px wide there is a phone layout: the lists fill up from the bottom, ticked items on top, the add field at the bottom, and only `#items` scrolls. Swiping sideways changes list. In both layouts, new items go last, the order is the same, and the tick box is on the right, near the thumb. Try changes in both layouts.
- Update `README.md` and this file when a change makes them wrong.
