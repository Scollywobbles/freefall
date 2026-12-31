# Freefall Isolated

Experimental Linux fork for KDE Plasma 6 on Wayland. Start at [the review guide](REVIEW.md) before authorizing an account. This branch has an independent browser login and a single-question text client. The original overlay is available as an optional, offline demo.

**Live Skydive is disabled.** The documented [ChatGPT plan interface for open-source apps](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) supports Responses API requests. It does not document a Skydive session grant. Its [limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations) exclude live audio, video input and native computer use. There is no fallback to Codex. This project is unofficial.

## Check the source first

Use a new checkout on the host. Ignore the upstream release downloads, old AppImages and installation scripts. The changes are on the `isolated-login` branch. Do not run as root or source the upstream development environment.

```sh
git clone --branch isolated-login --single-branch https://github.com/Scollywobbles/freefall.git freefall-isolated
cd freefall-isolated
git rev-parse HEAD
git diff --stat cb284a88fc5c57250c62a48f1bab03c9db11e91e HEAD
```

Compare the printed revision with the revision you reviewed on GitHub. Read [REVIEW.md](REVIEW.md) and the files it identifies before running anything.

## Bazzite and KDE

Use Konsole in your normal KDE session. The launcher uses the host's system Python 3.11 or newer, the distribution's Python cryptography package, Bubblewrap with user namespaces, libseccomp, a system CA bundle, KDE Wallet 6, gdbus, xdg-open and the default browser. A Python package installed only in your home or a virtual environment will be invisible to the worker. Check the system tools and run the offline checks first.

```sh
command -v bwrap kwallet-query gdbus xdg-open kde-open
/usr/bin/python3 -IB -c 'import cryptography, sys; print(sys.version, cryptography.__version__)'
./freefall-isolated --doctor
/usr/bin/python3 -IB -m unittest discover -s isolated -v
```

The doctor verifies the worker boundary and reports helper availability. It uses no account and never opens your wallet. The tests use synthetic credentials, mocked services and a local loopback callback. Stop if the checks fail. Do not bypass the launcher or disable sandbox controls.

## Optional account use

Only after review, run one of these commands.

| Command | What happens |
| --- | --- |
| `./freefall-isolated --login` | Opens the browser for authorization and checks the number of visible models. Sends no inference prompt. |
| `./freefall-isolated --ask` | Opens a fresh authorization flow. After verification, you can type one line for the first visible model. Enter on an empty line cancels. This can consume your ChatGPT plan allowance. |
| `./freefall-isolated --forget-registration` | Removes the local account mapping and retains the same host ID. Disconnect the app separately in ChatGPT to revoke access. |

Review the requested permissions on OpenAI's sign-in page. The app name hint is **Freefall Isolated**. Never paste a password, API key, browser code or Codex file into the terminal. Your browser may already have a ChatGPT session. Independent authorization does not guarantee another password prompt.

KDE Wallet holds a random host ID and, after successful sign-in, the issued client ID and verified account identifier. No access, identity or refresh token is saved by the client. Exiting ends the local session. The browser and OpenAI manage their own sessions. For one installation, use one command at a time.

If the wallet helper cannot create a new password, open KDE Wallet Manager, unlock `kdewallet`, and create **only** a missing password entry named `FreefallIsolated-v1` under `Passwords` with the literal value `null`. Do not replace an existing entry. There is no plaintext fallback.

## Optional local overlay

The login and text client do not require Rust. To test the scripted overlay with a recent Rust toolchain, review the native code and build dependencies first, preferably on a separate build system without account data.

```sh
cargo test --locked
cargo build --release --locked --bin freefall
./freefall-isolated --demo
```

The demo expects a local `wayland-N` socket, a compositor supporting layer shell and a working network namespace. It runs separately from sign-in, draws fixed examples and has no microphone, account, remote input or screen-sharing feature. Building code with Cargo runs dependency build scripts outside the runtime sandbox.

## Verification status

Offline Linux testing covers the new login logic, simulated provider responses, fake wallet, real Bubblewrap worker and local denial callback. A live OpenAI sign-in, real KDE Wallet integration, the Bazzite desktop and the optional Rust build still need independent validation. The requested scopes omit offline access. Server acceptance of this reduced set is unverified. A refused registration stops the command.

Upstream Android, Windows, release and packaging material is outside this Linux experiment. Do not use it to install or publish this branch. Changes to the checkout or system helpers change what you are trusting. Keep your reviewed revision pinned.
