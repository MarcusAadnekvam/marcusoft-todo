# Todo

Personal todo and shopping lists. One web app for phone and computer that works
offline and syncs when it can. Built for a single user.

## Run it on this machine

```bash
cd ~/src/todo-app && .venv/bin/python -m todo_app --local
```

Open http://localhost:8765. The data is in `data/todo.db`.

`--local` means no login, and only this machine gets in.

First time on a new machine:

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
```

## Run it behind Cloudflare Access

Without `--local`, the app checks Cloudflare's signed token on every request, and
only accepts the login in `TODO_ALLOWED_USER`:

```bash
TODO_ALLOWED_USER=you@example.com TODO_CF_TEAM=your-team TODO_CF_AUD=the-aud-tag .venv/bin/python -m todo_app
```

The installed app opens from its own copy, also when the login has expired. It then
shows a link to `/login`, which goes through Cloudflare and back to the app. Changes
wait on the device until then.

## Run it behind Tailscale

With `TODO_AUTH=tailscale`, the app accepts the Tailscale login in `TODO_ALLOWED_USER`:

```bash
TODO_AUTH=tailscale TODO_ALLOWED_USER=you@example.com .venv/bin/python -m todo_app
```

```bash
sudo tailscale serve --bg 8765
```

**Never make the port reachable from the network.** The app trusts the login name
that `tailscale serve` adds, so anyone who reaches the port directly could fake it.
Keep it on `127.0.0.1`. In Docker, publish it as `127.0.0.1:8765:8765`.

| Setting | Default | |
|---|---|---|
| `TODO_AUTH` | `cloudflare` | `cloudflare` or `tailscale` |
| `TODO_ALLOWED_USER` | none | The one login that gets in |
| `TODO_CF_TEAM` | none | The name in `https://<team>.cloudflareaccess.com` |
| `TODO_CF_AUD` | none | The Access application's AUD tag |
| `TODO_DB` | `data/todo.db` | Database file |
| `TODO_HOST` | `127.0.0.1` | See the warning above |
| `TODO_PORT` | `8765` | |

## Test

```bash
.venv/bin/pytest
```

## How it fits together

- `src/todo_app/auth.py`: who gets in. The only file that knows about Cloudflare and Tailscale.
- `src/todo_app/db.py`: storage, validation and sync.
- `src/todo_app/main.py`: web server and security headers.
- `static/store.js`: the copy on the device, the queue of unsent changes, and sync.
- `static/app.js`: the interface.
- `static/sw.js`: keeps the app's own files on the device. Add new files to its list.

Devices send changes to single fields, and the last one to reach the server wins.
Deleting only hides a row, so it can be undone, reaches other devices, and lets
bought items be suggested again.

## Deploy

The server checks `main` every hour. It runs the tests in Docker, tries the new
version beside the old one, and then swaps. Only commits signed with a trusted SSH
key are deployed by themselves, so sign them:

```bash
git config gpg.format ssh && git config user.signingkey ~/.ssh/id_ed25519.pub && git config commit.gpgsign true
```

Anything else on `main`, such as a merge done on GitHub, waits until it is approved on
the server with `todo-approve`. It shows the changes first.

After changing a dependency, update `requirements.txt` or `requirements-dev.txt` too.
The Docker build installs exactly what they list.
