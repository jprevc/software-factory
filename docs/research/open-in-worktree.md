# Opening a Work item in a VS Code worktree from the dashboard

Research for [#6](https://github.com/jprevc/software-factory/issues/6), done 2026-12-11. It feeds the decision
ticket "Where the open-in-worktree action lives and how it behaves".

The setup: the dashboard (Django + htmx) runs on bosgame and is viewed over the LAN or Tailscale. `wt <GitHub
issue or PR URL>` runs on the desktop: it finds the repo's clone in `~/git`, makes a worktree `~/git/<repo>-<n>`
(for a PR, on the PR's branch; for a fork's PR it skips `uv sync`) and runs `code --new-window` on it
(`~/.local/bin/wt --help`). The question is how a click in the desktop's browser can run `wt <url>` on the
desktop, and how the dashboard can hide the action on machines where it can't.

Versions on the desktop on 2026-12-11: Google Chrome 159.0.8154.58, VS Code 1.149.1 (Microsoft's .deb),
xdg-utils 1.2.1. The desktop's Tailscale address is `100.70.28.72`.

## What is already there

The desktop already has a custom URL scheme for exactly this, set up for a Firefox bookmarklet
(`~/git/home/docs/workstation.md`, "`wt:` links"):

- `~/git/home/applications/wt-url.desktop`, symlinked into `~/.local/share/applications/`, with
  `Exec=wt-url %u` and `MimeType=x-scheme-handler/wt;`. `~/.config/mimeapps.list` has
  `x-scheme-handler/wt=wt-url.desktop` under `[Default Applications]`.
- `~/git/home/bin/wt-url` takes `wt:<percent-encoded URL>`, decodes it, accepts only
  `^https://github\.com/<owner>/<repo>/(pull|issues)/<n>` whose owner is in `WT_URL_OWNERS` (default
  `jprevc`), refuses anything else with a desktop notification, **rebuilds** the URL as
  `https://github.com/<owner>/<repo>/<kind>/<n>` so nothing else from the link reaches wt, and runs wt in a
  Ptyxis window that stays open if wt fails or warns.

So option B below is not hypothetical: a dashboard link `wt:https%3A%2F%2Fgithub.com%2Fjprevc%2F...` works on
this desktop today, from any browser that hands unknown schemes to the OS.

Note: the issue says the browser is Chrome, but the desktop's default browser is Firefox
(`xdg-settings get default-web-browser` → `firefox_firefox.desktop`) and the `wt:` bookmarklet is a Firefox one.
Both browsers hand a custom scheme to the desktop's handler; the Chrome specifics are below.

## A. `vscode://` URIs

### What VS Code's built-in handler can do

VS Code's .deb registers `x-scheme-handler/vscode` with `Exec=/usr/share/code/code --open-url %U`
(`/usr/share/applications/com.microsoft.VSCode.UrlHandler.desktop`, observed 2026-12-11). The documented URL
forms ([Command line docs, "Opening VS Code with URLs"](https://code.visualstudio.com/docs/configure/command-line),
read 2026-12-11) are:

- `vscode://file/{full path to project}/` (open a folder), `vscode://file/{path}:line:column` (a file),
- `vscode://settings/{setting-id}`, `vscode:extension/{publisher}.{name}` (show an extension),
- `vscode://vscode.git/clone?url={url}` (clone a repo),
- `vscode://vscode-remote/{remoteName}+{authority}/{path}`,
- `vscode://agents/new?prompt=...&workspace=...`,
- `vscode://{publisher}.{extensionName}/{path}?{query}`: "Send a request to an extension (URI handler)".

None of the built-in forms runs a program or creates a worktree. `vscode://file/...` can only open a folder
that already exists, so it could open `~/git/<repo>-<n>` after wt has made it, but not make it. The dashboard
would also have to know desktop paths. `vscode.git/clone` clones a fresh repo, which is not what wt does.

Behaviour worth knowing (VS Code source, `src/vs/code/electron-main/app.ts`, `main`, read 2026-12-11):

- A `?windowId=_blank` query parameter makes VS Code handle the URL in a new window; otherwise it goes to an
  existing one.
- Opening a local `file` path through the protocol handler shows a warning dialog, "An external application
  wants to open '…' in Code. Do you want to open this folder?", with a checkbox "Allow opening local paths
  without asking". It's controlled by `security.promptForLocalFileProtocolHandling` (default `true`).

### An extension with a UriHandler

The extension route is the only way to make `vscode://` run something. From the API
([`vscode.d.ts`, `window.registerUriHandler`](https://github.com/microsoft/vscode/blob/main/src/vscode-dts/vscode.d.ts),
read 2026-12-11):

> In case there are multiple windows open, the topmost window will handle the uri. A uri handler is scoped to
> the extension it is contributed from […] The uri-scheme must be `vscode.env.uriScheme`; The uri-authority
> must be the extension id (e.g. `my.extension`); The uri-path, -query and -fragment parts are arbitrary. […]
> An extension can only register a single uri handler in its entire activation lifetime.

The [`onUri` activation event](https://code.visualstudio.com/api/references/activation-events#onUri) activates
the extension when such a URI is opened.

So a ~30-line private extension, e.g. `jprevc.wt-link` installed from a `.vsix`, would:

1. declare `"activationEvents": ["onUri"]` and `"extensionKind": ["ui"]` (so it runs on the desktop even if
   the topmost window is a remote one),
2. in `handleUri`, read `url` from the query, check it against the same regex and repo allowlist as `wt-url`,
   rebuild it, and run `wt` with `child_process.execFile` (no shell), showing failures in a notification or an
   output channel.

Prompts: VS Code's workbench asks "Allow '{extension}' extension to open this URI?" with "Do not ask me again
for this extension" the first time, unless the extension is in `extensions.confirmedUriHandlerExtensionIds`
(`src/vs/workbench/services/extensions/browser/extensionUrlHandler.ts`, read 2026-12-11). Chrome's external
protocol dialog (below) comes first, for the `vscode` scheme.

Costs compared with B: a TypeScript extension to build, package and reinstall when it changes; VS Code must be
started (the URI starts it if it isn't); wt's output goes to a notification instead of a terminal; and a
`vscode:` "Always allow" in Chrome is granted for every `vscode://` URL from that origin, not just this
extension's.

Existing extensions: I found no maintained Marketplace extension that runs a shell command from a `vscode://`
URI. A search turned up `mattorp/vscode-execute-command` (`vscode://mattorp.vscode-execute-command?cmd=…&token=…`),
but its GitHub repo returns 404 as of 2026-12-11, and a generic "run any command" handler is the wrong shape
here anyway: the argument must be constrained to issue/PR URLs. A private extension would be needed.

## B. A custom URL scheme registered with xdg

### Setup

How a scheme reaches a program on Linux:

- Chrome on Linux opens external URLs with `xdg-open` when not sandboxed (a Flatpak/Snap build goes through
  xdg-desktop-portal's OpenURI, which resolves schemes only through .desktop associations)
  ([`chrome/browser/platform_util_linux.cc`](https://chromium.googlesource.com/chromium/src/+/HEAD/chrome/browser/platform_util_linux.cc),
  `HEAD` read 2026-12-11).
- xdg-open maps a scheme to the pseudo MIME type `x-scheme-handler/<scheme>` (`/usr/bin/xdg-open` from
  xdg-utils 1.2.1: `filetype="x-scheme-handler/$scheme"`). The default handler for it is read from
  `mimeapps.list`, first `$XDG_CONFIG_HOME/$desktop-mimeapps.list`, then `$XDG_CONFIG_HOME/mimeapps.list`, …
  ([MIME Applications Associations spec 1.0.1](https://specifications.freedesktop.org/mime-apps/latest/file.html)).
- The .desktop file's `Exec` gets the URL through `%u` ("A single URL"). Expanded field codes "must not be split
  into multiple arguments", so the URL arrives as one argv element
  ([Desktop Entry spec, Exec variables](https://specifications.freedesktop.org/desktop-entry/latest/exec-variables.html)).

The three commands are the ones in `workstation.md`: link the .desktop file into
`~/.local/share/applications/`, `xdg-mime default wt-url.desktop x-scheme-handler/wt`,
`update-desktop-database ~/.local/share/applications`. Already done on the desktop.

Scheme naming: don't use a `local+` prefix. Chromium treats schemes starting with `local+` as ones "that apps
declare must not be launched by web content" and blocks them for any web-initiated launch when
`kLocalOnlyAppProtocolPrefix` is on
([`external_protocol_handler.cc`](https://chromium.googlesource.com/chromium/src/+/HEAD/chrome/browser/external_protocol/external_protocol_handler.cc),
`HEAD` read 2026-12-11). `wt` is fine: it's not on Chromium's hard-coded denylist (`afp`, `data`, `file`,
`javascript`, `shell`, `vbscript`, `view-source`, …).

### How Chrome prompts

From Chromium `HEAD` (read 2026-12-11; `external_protocol_handler.cc`, `ui/views/external_protocol_dialog.cc`,
`app/generated_resources.grd`):

- A navigation to an unknown scheme shows a dialog titled "Open {APPLICATION}?" with "{ORIGIN} wants to open
  this application."
- The checkbox "Always allow {ORIGIN} to open links of this type in the associated app" is shown only if the
  `ExternalProtocolDialogShowAlwaysOpenCheckbox` policy isn't disabled **and** the initiating origin is
  potentially trustworthy: `MayRememberAllowDecisionsForThisOrigin` returns
  `initiating_origin && network::IsOriginPotentiallyTrustworthy(*initiating_origin)`. So a dashboard at
  `http://bosgame:8000` or `http://100.x.y.z:8000` gets the dialog **on every click**; at `https://…` it can be
  remembered.
- A remembered choice is stored per {origin, scheme} pair in a profile pref
  (`kProtocolHandlerPerOriginAllowedProtocols`). Another site launching `wt:` still gets the dialog.
- Anti-flood: after one external launch, further launches are blocked ("because a user gesture is required")
  until the user navigates by typing or a bookmark, or Chrome otherwise re-permits launches
  (`g_accept_requests`). One click opens one Work item, which is all the dashboard needs.
- The policy [`AutoLaunchProtocolsFromOrigins`](https://chromeenterprise.google/policies/auto-launch-protocols-from-origins/)
  (Chrome 85+) skips the dialog for listed {protocol, origin patterns}. On Linux, policies are JSON files in
  `/etc/opt/chrome/policies/managed/` ([Linux quick start](https://www.chromium.org/administrators/linux-quick-start/)).
  For example:

  ```json
  { "AutoLaunchProtocolsFromOrigins": [
      { "protocol": "wt", "allowed_origins": ["https://bosgame.<tailnet>.ts.net"] } ] }
  ```

  This needs root and makes Chrome show "Managed by your organization"; the per-origin checkbox does the same
  job without either, as long as the dashboard is on HTTPS.

HTTPS on the tailnet is cheap: `tailscale serve <port>` serves a local port at
`https://<device>.<tailnet>.ts.net` with an automatic certificate (tailnet HTTPS certificates must be enabled)
([Tailscale Serve docs](https://tailscale.com/kb/1312/serve), last validated 2026-01-20).

Firefox (the existing bookmarklet): the first `wt:` link asks which app opens `wt` links, with an "always"
checkbox (`workstation.md`).

### Security

Any web page can contain a `wt:` link, and with the user's click (or a script, for the first launch after a
navigation) the browser offers to launch it. What it can do is bounded by `wt-url`, not by the browser:

- Only `https://github.com/<owner>/<repo>/(pull|issues)/<n>` with an allowed owner gets through, and wt gets a
  rebuilt URL, never the page's string. wt itself is never given a branch name, path or flag from the link.
- Worst case, then: a hostile page makes you create a worktree of one of your own repos' issues or PRs and opens
  VS Code on it. For a PR from a fork, that's a stranger's code in a VS Code window; wt already skips
  `uv sync` for those. VS Code's automatic tasks (`.vscode/tasks.json` with `runOn: folderOpen`) don't run:
  `task.allowAutomaticTasks` defaults to `off` (`task.contribution.ts`, read 2026-12-11) and isn't set in the
  desktop's user settings.
- Tightening worth doing for the dashboard: replace the owner check with an allowlist of repos (the App repos,
  e.g. `WT_URL_REPOS="jprevc/software-factory jprevc/pursegraph …"`), so only repos the factory works on are
  accepted.
- The "Always allow" checkbox should only ever be ticked for the dashboard's HTTPS origin.

## C. A localhost agent

A small HTTP service on `127.0.0.1:<port>` on the desktop (a systemd user unit) with
`POST /open {"url": "…"}` that validates and runs wt, called by the dashboard with `fetch`.

### Chrome's Local Network Access

Private Network Access (CORS preflights) was replaced by Local Network Access (LNA), a permission prompt
([Chrome blog, 2025-06-09, updated 2025-09-29](https://developer.chrome.com/blog/local-network-access): the
prompt "is launching in Chrome 142"). In Chrome 145 the single permission was split into `local-network` and
`loopback-network` ([blink-dev Intent to Ship, LGTMs 2026-01-08/09](https://groups.google.com/a/chromium.org/g/blink-dev/c/Zl3P6NHhMBw)).

- Address spaces ([LNA spec draft, 2026-08-07](https://wicg.github.io/local-network-access/)): loopback is
  `127.0.0.0/8`, `::1`; local includes `10/8`, **`100.64.0.0/10` (Tailscale's range)**, `172.16/12`,
  `192.168/16`, `fc00::/7` (which contains Tailscale's `fd7a:115c:a1e0::/48`). So the dashboard, whether
  reached on bosgame's LAN address or its Tailscale address, is a *local* origin, and a `fetch` to
  `127.0.0.1` is a local→loopback request.
- `loopback-network` is "Required when connecting from a `public` or `local` origin to the `loopback` address
  space" ([Chrome's LNA guide](https://developer.chrome.com/docs/modern-web-guidance/guides/security/local-network-access),
  read 2026-12-11). The spec draft notes Chromium enforced only public→local and public→loopback at the time
  of writing; plan for the prompt either way.
- LNA permissions are "denied automatically in insecure (`http://`) top-level contexts" (same guide). So a
  dashboard on plain `http://` can't call the agent at all once enforcement applies; it must be on HTTPS.
- From an HTTPS page, `fetch("http://127.0.0.1:…", {targetAddressSpace: "loopback"})` declares the target so
  mixed-content checks don't block it (same guide).
- The page can check the state first: `navigator.permissions.query({name: "loopback-network"})`; don't query
  the legacy `local-network-access` name (same guide). The prompt should come from a user gesture.
- Enterprise policies exist to pre-grant (`LocalNetworkAccessAllowedForUrls`, `LoopbackNetworkAllowedForUrls`;
  names from Chromium-based browsers' policy docs, e.g.
  [Microsoft Edge](https://learn.microsoft.com/en-us/deployedge/microsoft-edge-policies/LocalNetworkAccessAllowedForUrls);
  I didn't confirm Chrome's version numbers).

### Security

The agent is a listening socket that runs a program, so it has to defend itself, not lean on the prompt:
check the `Origin` header against the dashboard's origin (CORS alone doesn't stop a "simple" request from
executing), check `Host` is `127.0.0.1:<port>` (DNS rebinding), require a secret token, accept only POST with
JSON, and validate the URL exactly as `wt-url` does. Other local processes and users can reach it too.

### Detection

This is the one option a page *can* detect: a `fetch` to `/ping` answers or fails. But on any other machine
that probe itself raises the LNA prompt, so it must not run on page load; it has to sit behind an opt-in anyway.

Costs: a daemon to keep running, an attack surface to harden, an HTTPS dashboard, an LNA prompt, and wt runs
headless (output must go to a notification or a terminal the agent opens). It buys detection and a JSON
result, which the dashboard doesn't need.

## D. Other options

- **Copy the command.** A button that copies `wt https://github.com/…/issues/42` for pasting in a terminal.
  Works on every machine, needs nothing installed, and can't be abused. `navigator.clipboard.writeText` needs
  a secure context ([MDN, 2025-11-30](https://developer.mozilla.org/en-US/docs/Web/API/Clipboard/writeText)),
  so on plain HTTP fall back to a selectable `<code>` element. This is the natural fallback for when the
  `wt:` link isn't enabled.
- **`navigator.registerProtocolHandler`** registers a *website* as the handler for `web+…` or safelisted
  schemes ([MDN, 2025-06-23](https://developer.mozilla.org/en-US/docs/Web/API/Navigator/registerProtocolHandler));
  it can't launch a local program and has no "is it registered?" query.
- **Server-side via SSH** (the dashboard runs `ssh desktop wt …`): rejected. It gives bosgame a shell on the
  desktop, wt opens VS Code on the desktop's session from a non-graphical login, and it cuts against the
  factory's rule that nothing gets a shell across the bosgame boundary
  ([ADR 0010](../adr/0010-what-leaves-bosgame.md)).

## Can the dashboard tell whether the action is available?

- **Registered OS protocol handler: no.** There is no web API for it. `registerProtocolHandler` is for web
  handlers only, and `navigator.getInstalledRelatedApps()` covers Android, UWP and PWAs declared in the
  manifest, not Linux desktop apps ([MDN, 2026-12-10](https://developer.mozilla.org/en-US/docs/Web/API/Navigator/getInstalledRelatedApps)).
  Blur/timeout tricks after clicking a link are guesses and break with the external protocol dialog.
- **Localhost probe:** only with option C, and it prompts (see above).
- **User agent:** "Linux" says nothing about wt being installed, and Chrome reduces the UA string. Not useful.
- **Tailscale identity:** behind `tailscale serve`, the backend gets `Tailscale-User-Login`/`-Name`
  (Serve docs), which identify the user, not the device; the docs don't say the backend learns the
  device or IP. Not enough to tell the desktop from the laptop.
- **Per-browser opt-in (localStorage or a cookie): yes, and enough.** A toggle "This browser can open
  worktrees (wt: links)" in the dashboard, stored in `localStorage` on that origin. The single Operator turns it
  on once in the desktop's browser. Where it's off, the action falls back to "copy `wt <url>`". It's per
  browser profile and per origin, which matches the handler (per machine) and Chrome's per-origin "Always
  allow". A cookie works the same if the server should render the link (htmx partials): `wt_links=1`.

## Comparison

| | A. `vscode://` + own extension | B. `wt:` scheme (xdg) | C. localhost agent | D. copy command |
|---|---|---|---|---|
| Desktop setup | build and install a .vsix | **already done** (`wt-url`) | systemd unit, token, hardening | none |
| Dashboard needs HTTPS | to remember the Chrome prompt | to remember the Chrome prompt | **required** (LNA) | for the Clipboard API only |
| Prompts | Chrome dialog, then VS Code's once | Chrome dialog; "Always allow" per origin on HTTPS | LNA `loopback-network` once per origin | none |
| What a hostile page gets | as B, if the extension validates | a worktree of an allowed repo's issue/PR | as B, if Origin/Host/token checks hold | nothing |
| wt's output | notification | Ptyxis window, kept on failure | notification | your terminal |
| Detectable by the page | no | no | yes (probe, prompts) | n/a |
| Works on other machines | no | no | no | yes |

## Recommendation

Use **B, the existing `wt:` scheme**, behind a **per-browser opt-in**, with **D (copy the command)** as the
fallback.

- The Work item's action is a plain link `wt:` + `encodeURIComponent(<issue or PR URL>)` when the opt-in is on
  in this browser, and a "copy `wt <url>`" button otherwise. No JavaScript is needed to launch; the opt-in
  check is a few lines (or a cookie read server-side).
- Serve the dashboard over HTTPS on the tailnet (`tailscale serve`), so the first click's Chrome dialog can be
  answered with "Always allow https://bosgame.… to open links of this type", and every later click goes straight
  to wt. On plain HTTP Chrome would ask on every click. `AutoLaunchProtocolsFromOrigins` is a root-only
  alternative if the dialog must never appear.
- Before the dashboard links to it, narrow `wt-url` from an owner check to a repo allowlist.

Why not the others: the handler, its validation and its terminal window already exist and work in both
Firefox and Chrome; `vscode://` only adds an extension to maintain and a second prompt for the same result,
because VS Code's built-in URLs can open a folder but not run wt; the localhost agent adds a daemon, an attack
surface and a mandatory HTTPS + LNA prompt, and its one advantage, detectability, is not needed when the
Operator opts in per browser.
