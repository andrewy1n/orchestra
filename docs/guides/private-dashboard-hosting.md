# Private dashboard hosting

Run the web dashboard on an always-on VM and reach it from your own devices over
Tailscale. The dashboard server stays on loopback (`127.0.0.1`). `tailscale serve`
proxies it to your tailnet, so nothing listens on a public address. The dashboard
has no authentication of its own; the tailnet is the access boundary.

The VM holds three things that your laptop keeps current:

- **Canon records**: a Turso embedded replica of the store.
- **Git refs**: a timer that fetches `main` and `phase/*`.
- **Deliver state**: a Syncthing folder with `<git-common-dir>/orchestra/deliver/`.

You install and sign in to Tailscale and Syncthing yourself. Orchestra does not
configure either.

## 1. Clone at the same absolute path

Phase `## Landing` sections record absolute repo paths from the machine that
planned the phase. Clone the repo on the VM at that same absolute path. If your
laptop repo is `/home/you/orchestra`, clone to `/home/you/orchestra` on the VM.
Another path shows those phases as missing refs.

The VM's `origin` must fetch without a prompt, for example with a read-only deploy
key or a stored token. The fetch timer sets `GIT_TERMINAL_PROMPT=0`.

```bash
git clone <origin-url> /home/you/orchestra
cd /home/you/orchestra
```

## 2. Detach HEAD

The fetch timer updates `refs/heads/main` and `refs/heads/phase/*`. Git refuses to
update the checked-out branch, so detach first. `deploy install --git-fetch` also
refuses to run on a branch.

The timer force-updates those branches to match `origin`, so use this checkout only
to view the dashboard. Install refuses when a local `main` or `phase/*` branch is
missing on `origin`, has commits that `origin` lacks, or is checked out in a worktree.
Push or delete such a branch, then run install again.

```bash
git switch --detach
```

## 3. Install Orchestra with the Turso extra

The checkout environment needs `orchestra[turso]` so the replica can be pulled.
`dashboard/bin/deploy` builds a separate release environment and installs the same
extra there, so the running dashboard can load `libsql`.

```bash
uv sync --extra turso
```

## 4. Configure the Turso replica

The clone already contains the Canon store configuration at `.canon/config.json`
and the schema snapshots under `.canon/schemas/`. Record data is not in git. For
this repository the data directory is the global store `~/.canon/<repo-name>/`,
for example `~/.canon/orchestra/`. Create that directory and write `remote.json`
there:

```bash
mkdir -p ~/.canon/orchestra
```

Save this as `~/.canon/orchestra/remote.json`:

```json
{
  "backend": "turso",
  "sync_url": "libsql://<database>-<org>.turso.io"
}
```

Use the same database URL as your laptop. The auth token is not in this file. The
store reads it from `CANON_TURSO_AUTH_TOKEN`.

Put the token in a private file and load it into the service environment with a
systemd drop-in. The drop-in survives later `deploy install` runs, which rewrite the
unit file itself. The service name includes the port; `8765` is the default.

```bash
mkdir -p ~/.config/orchestra ~/.config/systemd/user/orchestra-dashboard-8765.service.d
install -m 600 /dev/null ~/.config/orchestra/turso.env
printf 'CANON_TURSO_AUTH_TOKEN=%s\n' '<token>' > ~/.config/orchestra/turso.env
cat > ~/.config/systemd/user/orchestra-dashboard-8765.service.d/turso.conf <<'EOF'
[Service]
EnvironmentFile=%h/.config/orchestra/turso.env
EOF
```

Export the token and pull the initial replica. `deploy install` opens the store
read-only and needs that replica, including its record collection, to already
exist.

```bash
set -a; . ~/.config/orchestra/turso.env; set +a
uv run canon sync
```

## 5. Install the service with the git fetch timer

`install` checks that the new service can read Work, so keep the token exported in
the shell that runs it. Run it from the primary checkout.

```bash
dashboard/bin/deploy install --git-fetch
dashboard/bin/deploy status
```

Add `--auto-update` to also deploy merged dashboard code. See
[Local dashboard service](../../README.md#local-dashboard-service). Keep the service
on loopback; do not pass any option that changes its bind address. View logs with
`journalctl --user -u orchestra-dashboard-8765.service`. Each failed replica sync is
logged there. The dashboard keeps serving the last synced replica and shows
"Store sync failed" in its status bar until a sync succeeds.

To keep the user service running after you log out, run `loginctl enable-linger $USER`.

## 6. Publish it on the tailnet

```bash
tailscale serve --bg 8765
tailscale serve status
```

Open the `https://<vm-name>.<tailnet>.ts.net/` URL that `status` prints from a
device on your tailnet.

## 7. Sync deliver state with Syncthing

Deliver runs write their state under `<git-common-dir>/orchestra/deliver/` on the
laptop. The dashboard reads it from the same path on the VM. Find the path on the
laptop with:

```bash
echo "$(git rev-parse --path-format=absolute --git-common-dir)/orchestra/deliver"
```

Share that folder in Syncthing with one-way folder types:

- On the laptop, set the folder type to **Send Only**.
- On the VM, add the same folder at the same absolute path and set the type to
  **Receive Only**.

The VM never writes to the folder, so a stray edit there cannot reach the laptop. If
the VM shows "Locally Changed Items", use **Revert Local Changes**.
