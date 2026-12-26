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

Put the token in a private file:

```bash
mkdir -p ~/.config/orchestra
install -m 600 /dev/null ~/.config/orchestra/turso-token
printf '%s\n' '<token>' > ~/.config/orchestra/turso-token
```

Save this as `~/.canon/orchestra/remote.json`:

```json
{
  "backend": "turso",
  "sync_url": "libsql://<database>-<org>.turso.io",
  "auth_token_file": "~/.config/orchestra/turso-token"
}
```

Use the same database URL as your laptop. The dashboard service, the automatic
updater and your shell all read the token from that file. Do not supply it as
`CANON_TURSO_AUTH_TOKEN` in a systemd drop-in for the dashboard service: the updater
is a separate service and does not get it, so every automatic update fails.

If you set up the drop-in from an earlier version of this guide, add
`auth_token_file` to `remote.json`. Then remove the drop-in and run
`systemctl --user daemon-reload`.

Pull the initial replica. `deploy install` opens the store read-only and needs that
replica, including its record collection, to already exist.

```bash
uv run canon sync
```

## 5. Install the service with the git fetch timer

`install` checks that the new service can read Work. Run it from the primary checkout.

```bash
dashboard/bin/deploy install --git-fetch
dashboard/bin/deploy status
```

Add `--auto-update` to also deploy merged dashboard code. See
[Local dashboard service](../dashboard.md#local-dashboard-service). Keep the service
on loopback; do not pass any option that changes its bind address. View logs with
`journalctl --user -u orchestra-dashboard-8765.service`. Each failed replica sync is
logged there. The dashboard keeps serving the last synced replica and shows
"Store sync failed" in its status bar until a sync succeeds. When another
process holds the replica lock, the dashboard gives up waiting after 1.5 seconds
and tries again on a later refresh. A busy replica does not change the displayed
sync error or produce a log entry.

The `libsql` connection runs in a child process. The child ends itself when one
call takes more than 60 seconds, or when the first download takes more than 600
seconds. The replica lock stays held until the child has ended, also when the
parent process dies. A commit that gets no answer reports that its result is
unknown. Read the record before you try again. A sync that fails before a write
runs at most 3 times, with a pause of 1 second between attempts. An error after
the write starts is not tried again.

To keep the user service running after you log out, run `loginctl enable-linger $USER`.

## 6. Publish it on the tailnet

```bash
tailscale serve --bg 8765
tailscale serve status
```

Open the `https://<vm-name>.<tailnet>.ts.net/` URL that `status` prints from a
device on your tailnet.

### Allow merge actions on a delivery machine

On a machine with the local phase worktree and GitHub write access, put the
Tailscale logins that may merge in the primary checkout's untracked
`orchestra.local.toml`.

```toml
[dashboard]
merge_users = ["reviewer@example.com"]
```

When this setting is absent or empty, only direct loopback requests can start
merge actions. Tailscale Serve supplies the verified login. Keep the server on
loopback and use Tailscale Serve for remote access. A hosted dashboard that only
syncs deliver state still needs the phase worktree to accept a merge action.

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
