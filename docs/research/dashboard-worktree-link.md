# Opening a Work item in a VS Code worktree from the dashboard

Research for [#6](https://github.com/jprevc/software-factory/issues/6) (map [#5](https://github.com/jprevc/software-factory/issues/5)), checked on 2026-12-11.

The dashboard is served from bosgame at `http://bosgame:8600` (LAN and Tailscale). The Operator views it in Google Chrome 159 on the desktop, which runs Ubuntu 26.04 with GNOME. `wt <issue or PR URL>` (`~/.local/bin/wt`) makes the worktree and runs `code --new-window <dir>`. The question: how can a click in that browser run `wt <url>` on the desktop?

## Answer

Use the **`wt:` URL scheme that the desktop already has**. Have the dashboard link to `wt:<percent-encoded GitHub issue or PR URL>`. To remove Chrome's prompt, add one Chrome policy that lets the dashboard's origin launch `wt:` links. Render the link only in a browser that has said it has `wt`, using a cookie. No new software is needed on the desktop.

## What the desktop already has

The desktop already has a working `wt:` handler, set up for a Firefox bookmarklet (see `~/git/home/docs/workstation.md`):

- `~/.local/share/applications/wt-url.desktop`: `Exec=wt-url %u`, `MimeType=x-scheme-handler/wt;`.
- `~/.config/mimeapps.list`: `x-scheme-handler/wt=wt-url.desktop`.
- `~/.local/bin/wt-url` (in `~/git/home/bin`):
  - It decodes the link and accepts only `https://github.com/<owner>/<repo>/(pull|issues)/<n>` where `<owner>` is in `WT_URL_OWNERS` (default `jprevc`). It refuses anything else with a desktop notification.
  - It passes `wt` a URL it rebuilt itself, so nothing else from the link reaches `wt`.
  - It runs `wt` in a Ptyxis window, which stays open only if `wt` failed or warned.

The `vscode:` scheme is also registered (`xdg-mime query default x-scheme-handler/vscode` → `com.microsoft.VSCode.UrlHandler.desktop`, `Exec=/usr/share/code/code --ozone-platform=wayland --open-url %U`). There are no Chrome policies yet: `/etc/opt/chrome/policies/` does not exist. The system default browser is Firefox (`x-scheme-handler/http` → `firefox_firefox.desktop`). That does not matter here, because Chrome hands non-web schemes to the desktop's handler, not to the default browser.

## How Chrome launches a custom scheme on Linux

- Chrome checks every external-protocol launch in `ExternalProtocolHandler::GetBlockState` ([source](https://github.com/chromium/chromium/blob/main/chrome/browser/external_protocol/external_protocol_handler.cc)):
  - It always blocks one-letter schemes and a hard-coded deny list (`file`, `data`, `afp`, …).
  - It always allows `mailto`.
  - It allows launches that the `AutoLaunchProtocolsFromOrigins` policy permits.
  - It blocks `local+…` schemes from web pages when that feature is on. That does not affect `wt`.
  - It allows a remembered per-origin decision by the user.
  - Everything else gets a confirmation dialog.
- **Anti-flood:** after one launch, Chrome blocks further launches until the next user gesture ("Not allowed to launch … because a user gesture is required"). So a page cannot fire a series of launches, and a launch has to come from a click.
- **"Always allow" works only on secure origins.** `MayRememberAllowDecisionsForThisOrigin` returns `network::IsOriginPotentiallyTrustworthy(origin)`. `http://bosgame:8600` is not potentially trustworthy (it is neither HTTPS nor localhost). So Chrome neither shows nor stores "Always allow" for it, and asks on **every click**.
- On Linux, Chrome opens the URL through the XDG OpenURI portal or `xdg-open` ([platform_util_linux.cc](https://github.com/chromium/chromium/blob/main/chrome/browser/platform_util_linux.cc)). That resolves `x-scheme-handler/<scheme>` through `mimeapps.list`.

There are two ways to stop the prompt on every click:

1. **Policy (recommended).** [`AutoLaunchProtocolsFromOrigins`](https://github.com/chromium/chromium/blob/main/components/policy/resources/templates/policy_definitions/Miscellaneous/AutoLaunchProtocolsFromOrigins.yaml) (Chrome 85+, per profile, refreshes without a restart) "allows you to set a list of protocols, and for each protocol an associated list of allowed origin patterns, that can launch an external application without prompting the user". Origin patterns cannot hold a path. On Linux, policy files go in `/etc/opt/chrome/policies/managed/` ([policy_paths.cc](https://github.com/chromium/chromium/blob/main/components/policy/core/common/policy_paths.cc)). This is a one-time root write:

   ```json
   // /etc/opt/chrome/policies/managed/wt.json
   { "AutoLaunchProtocolsFromOrigins": [
       { "protocol": "wt", "allowed_origins": ["http://bosgame:8600"] } ] }
   ```

   Add the Tailscale origin too (for example `http://bosgame.<tailnet>.ts.net:8600`) if the dashboard is also opened by that name. Chrome matches the exact origin the page was loaded from.
2. **HTTPS.** [`tailscale serve 8600`](https://tailscale.com/kb/1312/serve) on bosgame gives `https://bosgame.<tailnet>.ts.net` a TLS certificate. That origin is trustworthy, so the "Always allow" checkbox appears ([`ExternalProtocolDialogShowAlwaysOpenCheckbox`](https://github.com/chromium/chromium/blob/main/components/policy/resources/templates/policy_definitions/Miscellaneous/ExternalProtocolDialogShowAlwaysOpenCheckbox.yaml) defaults to true). This needs no root on the desktop, but it changes how the dashboard is reached, which is a bigger change than one policy file.

## The options compared

### A. `wt:` custom scheme through xdg (recommended)

- **Desktop setup:** none beyond what exists, plus the policy file above if the prompt should go away. A fresh machine needs `wt-url.desktop` linked into `~/.local/share/applications`, `xdg-mime default wt-url.desktop x-scheme-handler/wt` and `update-desktop-database` ([mime-apps spec](https://specifications.freedesktop.org/mime-apps/latest/default.html): the default handler is the first desktop-file ID under `[Default Applications]` in `mimeapps.list`).
- **Chrome prompt:** without the policy, a confirmation dialog on every click (the origin is not secure, see above). With the policy, no dialog for `http://bosgame:8600`, and still a dialog for any other origin.
- **Security:** any web page can contain a `wt:` link, and with one click (Chrome requires a gesture), plus the dialog for any origin not in the policy, it can run `wt-url`. That is limited by what `wt-url` accepts:
  - Only issues and PRs in `WT_URL_OWNERS` repos, rebuilt into a clean URL.
  - The worst a hostile page can do is make a worktree of one of the Operator's own repos and open it in VS Code. `wt` runs `uv sync` there, which runs that repo's own build backend, code the Operator already trusts. For a fork's PR, `wt` skips `uv sync`, though the owner filter refuses foreign repos anyway.
  - The policy is limited to one origin, so it does not widen what other sites can do. Anything on the LAN that can serve pages as `bosgame:8600` is already the dashboard.
- **Availability:** see "How the dashboard can tell" below.

### B. `vscode:` URIs

[VS Code's URL handling](https://code.visualstudio.com/docs/configure/command-line) offers `vscode://file/<path>` (open a folder or file), `vscode://vscode.git/clone?url=…`, and `vscode://<publisher>.<extension>/<path>?<query>`. The last form is routed to an extension's `window.registerUriHandler`.

- `vscode://file/` only opens a folder that **already exists**. It cannot create a worktree or run `wt`. VS Code also asks before it opens such a path ("An external application wants to open '…' in Visual Studio Code. Do you want to open this file or folder?"), unless `security.promptForLocalFileProtocolHandling` is false (string checked in the installed VS Code 1.149.1 bundle).
- An extension URI would need a custom extension that shells out to `wt`. VS Code asks "Allow '<extension>' extension to open this URI?" with a "Do not ask me again for this extension" checkbox, stored in `extensions.confirmedUriHandlerExtensionIds` ([extensionUrlHandler.ts](https://github.com/microsoft/vscode/blob/main/src/vs/workbench/services/extensions/browser/extensionUrlHandler.ts)).
- Chrome still prompts for `vscode:` exactly as for `wt:`.
- The result is two prompts, an extension to build and maintain, and `wt` run from inside VS Code's extension host instead of a visible terminal. No benefit over A.
- `vscode://file/` is useful only to *reopen* a worktree that exists. The dashboard cannot know which ones exist, because it runs on bosgame.

### C. A localhost agent on the desktop

This would be a small HTTP server on `127.0.0.1:<port>` that the dashboard's page calls with `fetch`.

- **Reachability:** Chrome's [Local Network Access](https://developer.chrome.com/blog/local-network-access) gates requests from *public* pages to local or loopback addresses. Chromium [classifies](https://github.com/chromium/chromium/blob/main/services/network/public/cpp/ip_address_space_util.cc) RFC 1918 and CGNAT `100.64.0.0/10` (Tailscale) as `local`, and its comparison treats `local` and `loopback` as equal. So `http://bosgame:8600` → `127.0.0.1` is not gated today. The agent must still answer CORS, because the page and the agent are cross-origin.
- **Prompt:** none. That is the problem: nothing in the browser stands between a page and the agent.
- **Security:** worse than A. Any page on the LAN or tailnet can `fetch` it with no gesture and no dialog. So the agent must check `Origin` (an exact `http://bosgame:8600` match) plus a token, and must still filter URLs like `wt-url` does. Public pages are gated by Local Network Access, but that is a permission prompt the Operator could grant by mistake. It is also a daemon to keep running (a systemd user unit).
- **Benefit:** the dashboard could ask it "are you there?" and "does this worktree exist?", and get `wt`'s result back. The dashboard does not need either today.

### D. Other

- **Chrome Native Messaging.** It needs a Chrome extension. Pages talk to it only through that extension. Heavier than C for no gain.
- **`navigator.registerProtocolHandler`.** It registers a *web* URL as a scheme's handler. It cannot launch a local program.
- **SSH from bosgame to the desktop.** It would reverse the trust direction, and [ADR 0010](../adr/0010-what-leaves-bosgame.md) keeps bosgame from reaching into other machines' shells. Rejected.

## How the dashboard can tell whether the action works

No browser API tells a page whether a scheme has a handler. Chrome hands the launch to the OS and reports nothing back. Timing or focus-loss tricks (`blur` after `location = 'wt:…'`) are unreliable and still show the dialog. The dashboard therefore has to be told:

- **Recommended: a per-browser opt-in cookie.** A small "This browser can open worktrees" toggle (on the Now tab or a settings view) sets a long-lived cookie, for example `wt=1`. Django renders the "Open in VS Code worktree" action only when the request carries it. That matches "only has to work on the desktop", needs no list of IPs, and keeps the action out of phones and other machines.
- **Alternative: client address.** Show the action when `REMOTE_ADDR` is the desktop's LAN or Tailscale address, set in the dashboard's config. This breaks when addresses change, and is wrong if another browser on the desktop lacks the handler.

## Notes for the spec

- **Link form:**
  - `href="wt:{{ url|urlencode:'' }}"` with the issue or PR's `https://github.com/...` URL. `wt-url` accepts the encoded or the plain form and the `wt://` form.
  - Keep it a real `<a>`, so the click is a user gesture. Add `rel="noopener"`, and do not use `target="_blank"`, which would leave an empty tab.
- **Which Work items get the action:**
  - **Issues** and **Pull requests** in the App repos. Incidents live on the Board, `jprevc/factory-board`, which has no local clone to make a worktree in. For an Incident, link the Agent PR that fixes it, if there is one, not the Incident itself.
  - **Reports** get no action.
- **Owner filter:** `wt-url` refuses repos whose owner is not in `WT_URL_OWNERS`, so App repos under another owner need that variable set for the handler (`Environment=` is not available to `.desktop` files, so either change the default or wrap `Exec`).
- **Setup docs:** the policy file and the `xdg-mime` lines belong in `~/git/home/docs/workstation.md` next to the existing `wt:` entry, not in this repo.
