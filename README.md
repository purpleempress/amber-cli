# amber

A small, warm personal CLI toolkit for the terminal.

`amber` is a git-style dispatcher with a few tools under it, a shared bash
library, and matching shell prompts for **bash** and **fish**. It's pure
**bash + curl + jq**, so there's nothing to compile and no runtime to install.
Drop an executable in `tools/` and it shows up as a subcommand. Releases are
GPG-verified before anything lands on your `PATH`, and everything it touches
(symlinks, rc edits, the motd) can be undone.

What's in the box:

- **`amber`** -- a git-style dispatcher: management verbs (`update`, `doctor`,
  `link`, `config`, …) plus dynamically-discovered tools.
- **`ask`** -- a terminal assistant using OpenRouter or another OpenAI-compatible
  endpoint; reads stdin as context.
- **`qq`** -- captures and scrubs your terminal screen, then asks the model to
  diagnose what went wrong.
- **`dcls`** -- a prettier, cross-project `docker compose ps`.
- **`ipl`** -- resolve a hostname/IP and geolocate every address.
- **`ports`** -- what's listening, by port, with exposed sockets flagged; `ports 22` or `ports /run/x.sock` for just one.
- **`wx`** -- terminal weather, by place name or your IP.
- **`prs`** -- your open GitHub PRs and review requests.
- **`define`** -- look up a word (definitions + synonyms).
- **`disk`** -- disk usage by mount, colour-coded by how full.
- **`svc`** -- systemd services at a glance; failures in red.
- **`cert`** -- TLS certificate expiry for a host.
- **`lib`** -- the shared library every tool sources (Chat Completions client,
  rendering, secret scrubbing, signature verification, config, glyphs).
- **shell prompts** -- a context-aware, per-host-coloured prompt for both bash
  (`prompts/prompt.bash`) and fish (`prompts/prompt.fish`).

> **Linux-first.** The toolkit relies on `readlink -f` (GNU/coreutils) and
> other GNU behaviours. It is developed and tested on Linux.

---

## Install

### Quick one-liner

```bash
curl -fsSL https://raw.githubusercontent.com/purpleempress/amber-cli/main/install | bash
```

`| sh` works too -- the installer re-execs itself under bash if a POSIX shell
started it.

### Recommended: download, read, then run

Piping a remote script straight into a shell means trusting it sight unseen.
The safer two-step -- **and the one we recommend** -- is to download
`install`, **read it first** (in particular, check the pinned
`AMBERCLI_SIGNING_FPR` near the top -- this is the trust anchor for every
release; see [Security model](#security-model--verifying-releases)), and only
then run it:

```bash
curl -fsSLO https://raw.githubusercontent.com/purpleempress/amber-cli/main/install
less install          # read it -- confirm the pinned fingerprint
bash install
```

### Install location & flags

| Mode | Library (`LIB_DIR`) | Symlinks (`BIN_DIR`) |
| --- | --- | --- |
| per-user (`--user`) | `~/.local/share/amber` | `~/.local/bin` |
| system-wide (`--system`) | `/usr/local/lib/amber` | `/usr/local/bin` |
| `$AMBERCLI_PREFIX` set | `$AMBERCLI_PREFIX/lib/amber` | `$AMBERCLI_PREFIX/bin` |

Without a flag, the installer picks the mode for you:

- **As root** (for example `sudo bash install`), it installs system-wide.
- **As a normal user**, it asks `Install amber system-wide for all users? This
  uses sudo. [y/N]`. Answering yes re-runs the installer with `sudo`; the
  default is a per-user install. With no terminal to ask on, it installs
  per-user without asking.

```bash
bash install                    # asks (normal user) or system-wide (root)
bash install --user             # per-user, no question
bash install --system           # system-wide; re-runs itself with sudo if needed
AMBERCLI_PREFIX=/tmp/amber bash install   # install into a custom prefix
```

`$AMBERCLI_PREFIX` takes precedence over both flags, never asks and never uses
sudo; it is the primary testing hook (install into a throwaway dir). When piped
(`curl ... | bash`) there is no installer file to re-run, so choosing a
system-wide install fetches the installer again from the canonical URL and
runs that with sudo.

A system-wide install leaves per-user config alone: each user sets their own
key with `amber set apikey`. Update it with `sudo amber update`.

The installer **does not edit your shell config**. If `BIN_DIR` is not already
on your `PATH`, it prints the exact line to add, e.g.:

```bash
export PATH="$HOME/.local/bin:$PATH"        # bash/zsh
fish_add_path ~/.local/bin                  # fish
```

The install is rerunnable. It verifies the selected release before applying it
to an existing checkout or publishing a fresh install. After it finishes, run
`amber doctor` to confirm the installation.

---

## Commands

`amber <verb>` runs a management command; `amber <tool>` runs a tool from
`tools/`; bare `amber` prints help and the discovered tool list.

| Command | What it does |
| --- | --- |
| `amber list` | List management commands and discovered tools. |
| `amber version` | Print the version (`git describe --tags`, else the short commit SHA). |
| `amber doctor` | Health check: paths, `PATH`, deps, signing pin, verified ref, key/config state, glyphs, prompt + motd status. |
| `amber link [--system]` | Symlink `amber` + all tools into `BIN_DIR` (idempotent). |
| `amber unlink [--system]` | Remove only the symlinks in `BIN_DIR` that resolve into `LIB_DIR`. |
| `amber update [--stable\|--edge] [--no-verify]` | Fetch, **verify the signature**, then fast-forward + relink. |
| `amber uninstall` | Unlink, then optionally remove the library (config is preserved). |
| `amber config get <key>` | Print a config value (`apikey`, `baseurl`, `githubtoken`, `model`, `glyphs`). |
| `amber config set <key> [value]` | Set a config value (no-echo prompt when value omitted). |
| `amber config glyphs <unicode\|ascii>` | Switch glyph mode. |
| `amber set <apikey\|baseurl\|githubtoken\|model> [value]` | Convenience setter with a secure no-echo prompt. |
| `amber install-prompt [--shell bash\|fish\|both]` | Wire the prompt into your shell (backed up, reversible). |
| `amber uninstall-prompt [--shell bash\|fish\|both]` | Reverse `install-prompt`. |
| `amber install-motd` | Install a login banner for **all users** (sudo). |
| `amber uninstall-motd` | Remove the installed motd (sudo). |

**`amber update` channels:**

- *(default)* -- track the current branch's upstream (fast-forward only). A
  release install sits at a signed tag (detached HEAD), so the default falls
  back to the latest release tag, same as `--stable`.
- `--stable` -- check out the latest `vX.Y.Z` release tag.
- `--edge` -- fast-forward `main`.
- `--no-verify` -- skip signature verification (**discouraged**; see below).

In every channel the order is **fetch → resolve target → verify → apply**, so
unverified code never lands in the working tree. A failed verification aborts
and leaves you on the current, already-trusted ref.

---

## Tools

### `ask` -- terminal assistant

Streams a response from an OpenAI-compatible Chat Completions endpoint, renders
it in the terminal, and lists any citations. Reads **stdin as extra context**
when stdin is not a TTY. OpenRouter is the default; its web search plugin is
on unless you pass `--no-search`. Search can incur extra charges. `ask` needs
`curl` and `jq`.

```
ask [options] <question>
<command> | ask [options] <question>
```

| Flag | Meaning |
| --- | --- |
| `-m`, `--model <id>` | Chat model ID (overrides `$AMBERCLI_MODEL`). |
| `--no-search` | Disable OpenRouter web search. |
| `--raw` | Plain output without styling or citations. Terminal controls are still encoded. |
| `--yes` | Assume yes to prompts (e.g. the jq install prompt). |
| `--version` | Print the amber version and exit. |
| `-h`, `--help` | Show help. |

Options go right after `ask`. From the first word of the question on,
everything is part of the question, including words that look like options:
`ask what does -m do` asks about `-m`. Use `--` before a question that itself
starts with `-`, e.g. `ask -- -v vs -vv?`.

Override the system prompt with `$AMBERCLI_SYSTEM`, or by placing a file at
`~/.config/amber/system`.

```bash
ask how do I find files larger than 1G
journalctl -u nginx -n50 | ask 'why is nginx failing to start?'
ask --no-search 'rewrite this regex to be POSIX-safe: \d+'
```

### `qq` -- diagnose your screen

Captures the current terminal screen, strips `qq`'s own invocation line,
scrubs common secret formats, and asks the model to diagnose it. With no question
it defaults to *"explain what's happening here, especially any errors."*

```
qq [options] [question]
```

It accepts the same flags as `ask` (`-m/--model`, `--no-search`, `--raw`,
`--yes`, `--version`, `-h`), and likewise only right after `qq`: everything
from the first word of the question on is part of the question. Override the system prompt with `$AMBERCLI_QQ_SYSTEM` or
`~/.config/amber/qq-system`.

> **`qq` needs a capture-capable terminal.** By default it uses
> **kitty** via `kitty @ get-text --extent=screen`, which requires kitty's
> remote control to be enabled. In `kitty.conf`:
>
> ```conf
> allow_remote_control yes        # or: allow_remote_control socket-only
> ```
>
> then restart kitty. For any other terminal/multiplexer, set
> `$AMBERCLI_QQ_CAPTURE_CMD` to a command that prints the screen.

```bash
qq
qq 'why did the build fail?'
AMBERCLI_QQ_CAPTURE_CMD='tmux capture-pane -p' qq          # tmux
AMBERCLI_QQ_CAPTURE_CMD='wezterm cli get-text' qq          # wezterm
```

`qq` strips its own command from the bottom of the capture using a prompt
marker, defaulting to `$(whoami)@$(hostname -s)`. If your prompt doesn't
contain that string, set `$AMBERCLI_QQ_PROMPT_MARKER` to a substring of your prompt
line so `qq` knows where its own invocation begins. (If the marker never
appears, `qq` fails open and keeps the whole capture.)

### `dcls` -- global docker overview

A prettier, cross-project `docker compose ps`: every compose **project** and the
containers under each, grouped and colour-coded by state. A clean exit (0) of a
stopped container stays calm grey; a non-zero exit goes red, so a crash jumps out
and a deliberately-stopped one-shot container doesn't cry wolf.

```
dcls
```

Needs `docker`. Run it from anywhere -- it ignores the current directory.

### `ipl` -- ip/host geolocation

Resolves a hostname's IPs (or takes an IP directly) and geolocates each via
ipwho.is.

```
ipl <hostname-or-ip>
```

Needs `curl` + `jq` and network access. Hostnames resolve through `getent`, so
`/etc/hosts` and DNS both apply.

### `ports` -- what's listening

A tidy view of every listening TCP/UDP socket: protocol, bind address:port, and
the process behind it. Sockets bound to all interfaces (`0.0.0.0` / `::`) are
flagged amber as exposed; loopback-only sockets stay grey.

```
ports              # every listening TCP/UDP socket
ports 5432         # only what listens on port 5432 (TCP and UDP)
ports /run/docker.sock   # only that Unix socket (or @name for an abstract one)
```

A socket path can be relative or go through a symlink (`/var/run/...`). With a
port or socket, `ports` exits 1 when nothing is listening there, so it works in
scripts: `ports 8080 >/dev/null || start-server`.

Needs `ss` (iproute2). Run with `sudo` to see process names you don't own.

### `wx` -- terminal weather

Current conditions plus a short forecast, from open-meteo (no API key). Pass a
place name, or nothing to locate yourself by public IP.

```
wx                       # weather where you are
wx kyoto                 # a named place
wx --fahrenheit london   # imperial units
```

Needs `curl` + `jq` and network access.

### `prs` -- your GitHub pull requests

Lists the PRs you've opened and the ones waiting on your review.

```
prs
```

Needs a GitHub token (first found wins): `$GITHUB_TOKEN`, `amber set githubtoken`,
or a logged-in `gh` CLI.

### `define` -- look up a word

Definitions, part of speech, and synonyms from the free Dictionary API.

```
define ephemeral
```

Needs `curl` + `jq` and network access.

### `disk` -- disk usage

Usage per real filesystem (pseudo mounts like tmpfs/overlay are skipped), with a
bar that goes green under 70%, amber 70-90%, and red at 90%+.

```
disk
```

### `svc` -- systemd services

Failed units in red, then a dim running/total summary. A healthy system is quiet.

```
svc
```

Needs `systemctl`.

### `cert` -- TLS certificate expiry

Days until a host's certificate expires: green with runway, amber as it nears,
red when it's close or already past.

```
cert example.com          # port defaults to 443
cert example.com:8443
```

Needs `openssl`.

---

## Environment variables

| Var | Meaning | Default |
| --- | --- | --- |
| `AMBERCLI_PREFIX` | Install prefix override (`LIB=$_/lib/amber`, `BIN=$_/bin`). | unset |
| `AMBERCLI_BASE_URL` | Chat API base URL; the client appends `/chat/completions`. | `https://openrouter.ai/api/v1` |
| `AMBERCLI_MODEL` | Model ID for the selected endpoint. | `openai/gpt-6.2-sol` on OpenRouter; required elsewhere |
| `AMBERCLI_API_KEY` | Per-invocation bearer key override; an empty value suppresses auth. | unset |
| `OPENROUTER_API_KEY` | Fallback key, used only for `https://openrouter.ai/api/v1`. | unset |
| `OPENAI_API_KEY` | Fallback key, used only for `https://api.openai.com/v1`. | unset |
| `AMBERCLI_AUTOINSTALL` | `1` ⇒ skip the jq-install y/N prompt. | unset |
| `AMBERCLI_AUTO_UPDATE` | `1` ⇒ the update check may auto-run `amber update`. | unset (notify-only) |
| `AMBERCLI_NO_UPDATE_CHECK` | `1` ⇒ never check for updates. | unset |
| `AMBERCLI_GLYPHS` | `unicode` or `ascii`. | `unicode` (ascii if unset & non-UTF-8 locale) |
| `AMBERCLI_QQ_CAPTURE_CMD` | Screen-capture command for `qq`. | kitty remote control |
| `AMBERCLI_QQ_PROMPT_MARKER` | Marker used to strip `qq`'s own invocation. | `$(whoami)@$(hostname -s)` |
| `AMBERCLI_SYSTEM` | Override `ask`'s system prompt. | built-in |
| `AMBERCLI_QQ_SYSTEM` | Override `qq`'s system prompt. | built-in |
| `AMBERCLI_BASH_RIGHT_PROMPT` | `1` ⇒ enable the experimental bash right-prompt. | unset (off) |
| `AMBERCLI_NO_VERIFY` | `1` ⇒ bypass release signature verification (**discouraged**). | unset |

---

## Config

Config lives in `~/.config/amber/` (honouring `$XDG_CONFIG_HOME`). Secrets and
overrides go in `~/.config/amber/env`, a shell-sourceable `KEY=value` file kept
**`chmod 600`**. `lib` sources it at load. Logical config keys map to env
vars: `apikey → AMBERCLI_API_KEY`, `baseurl → AMBERCLI_BASE_URL`,
`model → AMBERCLI_MODEL`, `githubtoken → GITHUB_TOKEN`, `glyphs → AMBERCLI_GLYPHS`.

### OpenRouter (default)

```bash
amber set apikey             # no-echo prompt; or export OPENROUTER_API_KEY
ask 'what changed in the latest Git release?'
qq --no-search
```

If upgrading from Gemini, put in an OpenRouter key and replace any saved
Gemini model ID with an OpenRouter model ID (e.g. `amber set model openai/gpt-6.2-sol`).
The old `GEMINI_API_KEY` assignment is left untouched but no longer used.

### Other Chat Completions endpoints

```bash
amber set baseurl http://localhost:11434/v1
amber set model my-local-model        # replace with the model ID served locally
```

Use a base URL, not the full `/chat/completions` URL. The endpoint must support
streamed Chat Completions. Non-OpenRouter endpoints never receive the OpenRouter
web search plugin. If the endpoint needs a key, use `amber set apikey` with no
value: passing a real key inline can expose it in shell history. `amber set
apikey` binds the saved key to the active base URL, so set the base URL first.
A keyless endpoint doesn't need a key. Use HTTPS for remote endpoints.

System-prompt override files: `~/.config/amber/system` (for `ask`) and
`~/.config/amber/qq-system` (for `qq`).

---

## Glyph modes

Prompts and tools draw a couple of status glyphs (a "cross" for nonzero exit,
a "hex" for docker compose):

| Glyph | unicode | ascii |
| --- | --- | --- |
| cross (nonzero exit) | `✘` | `x` |
| hex (docker compose) | `⬢` | `#` |

The mode is **unicode by default**, with an automatic fallback to **ascii**
when `$AMBERCLI_GLYPHS` is unset *and* your locale (`$LC_ALL`/`$LC_CTYPE`/`$LANG`)
isn't UTF-8. Switch explicitly with:

```bash
amber config glyphs ascii      # or: unicode
export AMBERCLI_GLYPHS=ascii       # per-session override
```

`ambercli_glyph`, `prompts/prompt.bash`, and `prompts/prompt.fish` all resolve glyphs from the
same rules, so bash and fish stay identical.

---

## Shell prompts

The prompt shows `[user@host] /path<segments>` then a newline and the `$`/`#`
indicator. The host's name is hashed to a stable, per-host colour, and
space-prefixed segments are appended for: nonzero exit code, docker compose
status (only when a compose file is in the cwd; one-shot containers that exited
cleanly with code 0 are ignored), git branch + dirty marker
(untracked files do **not** count as dirty), python venv, ssh, and root.

Install the prompt into one or both shells:

```bash
amber install-prompt                 # both shells present (default)
amber install-prompt --shell bash    # just bash
amber install-prompt --shell fish    # just fish
```

**fish** has a native right prompt: a dim `HH:MM` clock (plus the venv name
when a virtualenv is active). **bash** has no native right prompt; an
experimental, opt-in faked right-prompt is available:

```bash
AMBERCLI_BASH_RIGHT_PROMPT=1 amber install-prompt --shell bash
```

> **The bash right-prompt is experimental and fragile.** It uses
> save/restore-cursor tricks and `$COLUMNS`; on resize or line-wrap it can put
> the clock in the wrong place. It's off by default and degrades gracefully
> (it prints nothing rather than garbage when it can't place cleanly).

> ⚠️ **`install-prompt` edits your shell rc files** -- but it's backed up and
> reversible:
>
> - **bash:** a clearly-delimited managed block (`# >>> amber prompt >>>` …
>   `# <<< amber prompt <<<`) is written into `~/.bashrc`. A timestamped backup
>   (`~/.bashrc.amber-backup.<ts>`) is made first.
> - **fish:** a symlink is created at `~/.config/fish/conf.d/amber-prompt.fish`
>   pointing at the repo's `prompts/prompt.fish`. Any pre-existing real file there is
>   backed up first.
>
> Reverse it with `amber uninstall-prompt [--shell …]`: it removes the bash
> managed block (with another backup) and deletes the fish symlink.

---

## MOTD

`amber install-motd` installs a **dynamic** login banner -- it shows the host
(with the same per-host accent colour as the prompt), date, OS, kernel, uptime,
load, memory, disk, docker container counts, and IPs.

`amber install-motd` asks before changing the system MOTD for all users. It
requires `sudo` and a release that verifies against the pinned key.

- On Debian-style systems it installs the signed MOTD script at
  `/etc/update-motd.d/00-amber`, where PAM runs it at login.
- Elsewhere it writes a static snapshot to `/etc/motd` and keeps the original
  in root-owned `/etc/.amber-motd/`. Reinstallation preserves that original.
- `amber update` refreshes an existing MOTD from the verified commit.
  `amber uninstall-motd` removes the dynamic hook or restores the original
  static MOTD. The user config marker records the mode.

For a static MOTD installed by an older version, run `amber install-motd`
once to migrate its backup. If multiple dated backups exist under `/etc`,
retain the intended original there and move the other backups aside before
migration. Dynamic installations recognize the old marker automatically.

---

## Security model -- verifying releases

`amber` treats the code it's about to run as untrusted until a **GPG signature
from a pinned key** says otherwise. Both `install` and `amber update` verify
**before** anything lands on your `PATH`.

- The primary fingerprint and public key are embedded in `install`. The
  installer verifies independently of the fetched checkout. The installed
  updater uses the same verifier.
- Amber resolves the selected tag or branch to an immutable object ID. GPG
  validates that object in an ephemeral keyring against the pinned primary
  key or its signing subkey. Stable releases require a signed annotated tag.
  Edge and tracking-branch updates require a signed commit.
- The installer fetches into private staging on a fresh installation. It
  checks out the verified commit before loading any fetched code and publishes
  the finished checkout with an atomic rename. The updater serializes updates
  with the installer and checks HEAD, the index and working files against the
  selected commit.
  Commit-based updates require a fast-forward when the local branch exists.
- Git, GnuPG and `flock` are required for signed installs and updates.

To publish a fork, replace `AMBERCLI_SIGNING_FPR` and the public key in
`_ambercli_signing_key()` in `install`, then sign each stable release tag with
`git tag -s`. Amber's primary fingerprint is
`00FC77A24586FC735DA4AB26BE7CF33811ED73D4`.

`--no-verify` and `AMBERCLI_NO_VERIFY=1` explicitly bypass release verification
with a warning. Updates in this mode skip privileged MOTD refreshes.

### Process and terminal output

`ask` and `qq` pass request content to subprocesses through pipes and a private
scratch file. `ask`, `qq` and `prs` pass bearer tokens to curl through stdin.
Use stdin for confidential questions on multi-user hosts since command-line
arguments to Amber itself can be visible in process listings. The invoking
account and root can still inspect that account's processes.

Prompt metadata and remote response fields display control bytes as
`[control]`. Chat preserves line breaks and uses a built-in renderer for
interactive Markdown styling.

---

## Auto-update is notify-only by default

`amber` checks for new releases but **does not pull them on its own**. The
reasoning is supply-chain hygiene: you should get a chance to review what
changed (and re-confirm the pinned key) before code runs on your machine.

How it works:

- On each interactive run, `amber` surfaces any *pending* result from a previous
  check as a single dim line on **stderr** pointing you at `amber update`.
- A background refresh runs **at most once / 24h** (timestamp touched *before*
  the network call, so a hang can't cause hammering). It queries the latest
  release tag, falling back to the default-branch HEAD sha.
- It never blocks the foreground command and never errors out on network
  failure.

Knobs:

- `AMBERCLI_AUTO_UPDATE=1` -- opt into auto-updates. These still go through
  `amber update`, so **signatures are still verified** before anything is
  applied.
- `AMBERCLI_NO_UPDATE_CHECK=1` -- disable the update check entirely.

---

## Uninstall

```bash
amber uninstall              # remove symlinks; offer to remove the library
amber uninstall-prompt       # remove the prompt from both shells
amber uninstall-motd         # sudo
```

`amber uninstall` removes only the symlinks that resolve into `LIB_DIR`, then
asks whether to delete the library directory. **Your config
(`~/.config/amber/`) is always preserved.**

> Installed prompts and motd **update automatically** when you run
> `amber update` -- the bash block sources the repo's `prompts/prompt.bash`, the fish
> conf.d entry is a symlink to `prompts/prompt.fish`, and `amber update` refreshes the
> installed motd copy in place.

---

## Tests

Run `python3 tests/llm_cli.py` (Python 3.11+, `curl`, `jq`). The tests run the
CLI against a local HTTP fixture and do not need API credentials.

## License

[MIT](LICENSE) © 2026 amber (amber@flourish.ch)

## Tests

Run the local chat, release, MOTD, and terminal regression suite with
`python3 -B -m unittest discover -s tests -p '*_cli.py'`. The tests use isolated
installations, temporary signing keys, and local HTTP fixtures.
