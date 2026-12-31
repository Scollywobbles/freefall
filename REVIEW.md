# Reviewing Freefall Isolated

Compare against [upstream v0.28.0](https://github.com/colonelpanic8/freefall/tree/cb284a88fc5c57250c62a48f1bab03c9db11e91e). A fork alone makes no change to credential access. Review the actual executable path on this branch.

## 1. Removing implicit access

| File | Review focus |
| --- | --- |
| [Cargo.toml](Cargo.toml), [src/lib.rs](src/lib.rs) | One explicit binary, no auto-discovered targets or package build script. Only the offline preview modules are linked. Old UI, session, capture, portal, update and helper sources elsewhere in the repository are inactive. |
| [src/main.rs](src/main.rs), [src/protocol.rs](src/protocol.rs) | Closed command list. The native doctor reads display information and can query the local Wayland registry. The original authentication and signaling protocol is gone. |
| [src/demo.rs](src/demo.rs), [src/renderer.rs](src/renderer.rs), [src/ink.rs](src/ink.rs) | Fixed overlay script, no live backend. The native preview no longer uses the X11 layout or portal capture path. |
| [packaging/build-appimage.sh](packaging/build-appimage.sh) | Stops before bundling legacy executables. No old binary receives these protections automatically. |

Deleted `src/auth.rs`, `src/auth/profiles.rs`, `src/auth/profiles/tests.rs`, `src/usage.rs` and `src/session/planner/codex/agent.rs`. Check the old versions with `git show cb284a88fc5c57250c62a48f1bab03c9db11e91e:src/auth.rs`. Search results in the rest of the tree include historical tests and other platforms. Trace the active modules from the entry points.

## 2. Independent authorization

| File | Review focus |
| --- | --- |
| [freefall-isolated](freefall-isolated) | Trusted launcher uses isolated system Python and restarts with a short list of desktop variables. |
| [isolated/broker.py](isolated/broker.py) | Trusted host code accepts a fixed CLI, validates the exact OpenAI authorization URL and registration fields, opens the browser and handles terminal input. No shell strings. |
| [isolated/wallet.py](isolated/wallet.py) | Fixed password key in KDE Wallet, private pipes and readback checks. Lookup failures stop the flow. Only the broker uses it. |
| [isolated/sandbox.py](isolated/sandbox.py) | Inspect every mount, file descriptor, environment variable and syscall restriction. Failure stops execution. |
| [isolated/worker.py](isolated/worker.py) | Checks the private environment before authorization. Sends the browser URL, registration fields and final answer or count through bounded messages. |
| [isolated/identity.py](isolated/identity.py) | Independent dynamic client, PKCE S256, random state and nonce, loopback only, signed ID token validation and returning-account binding. No refresh path. |
| [isolated/plan.py](isolated/plan.py) | Fixed model catalog and public Responses endpoints, no tools or attachments. Requires a completed response and removes terminal controls. |

The sign-in worker receives its own temporary home, Python, system libraries, three reviewed Python source files and, for online use, DNS files and CA certificates. The user's home, Codex store, wallet, desktop sockets, host process tree, clipboard and microphone devices are not mounted. A new PID namespace and a socket filter prevent ordinary access to host processes and Unix services. The offline doctor denies socket creation. The separate demo gets one Wayland socket, no wallet, and its own network namespace.

**Limits of isolation.** The launcher, broker, wallet helper, browser, desktop, operating system and build tools run with their normal host privileges. They are trusted. Malicious changes to host code or other software running as your user can still reach your files. The online worker needs host loopback and internet access. Its socket policy allows IPv4 and IPv6 generally. The reviewed Python code restricts the actual HTTP destinations. A compromised network worker could abuse its own short-lived authorization. This is not an operating-system-wide guarantee against credential theft.

## Network and account checklist

- Authorization begins at `https://auth.openai.com/api/accounts/authorize`. The callback accepts only a loopback address and the exact path `/auth/callback`. A first registration uses `dynamic_agent_client`, then the issued client ID for exchange and later attempts.
- The worker contacts `https://auth.openai.com/api/accounts/oauth/token` and `https://auth.openai.com/.well-known/jwks.json`. Verify the issuer, audience, expiry, nonce, state, signing key and account comparisons. The worker requests `openid profile email resource.invoke chatgpt.tokens.use.direct`. It does not request offline access.
- The bearer goes to `https://api.openai.com/v1/models` and, only with an explicit typed question, `https://api.openai.com/v1/responses`. No background requests, auto-updates, unofficial session routes or silent token imports. The browser handles its own web traffic.
- The account link persists as three identifiers. Tokens live in worker memory and are discarded on exit. The app does not write a transcript. Terminal scrollback and browser history are outside this protection. Declining, timing out or failing verification stops the attempt.

## Reproduce the checks

Read the test fixtures before running them. [Sandbox tests](isolated/test_sandbox.py) create a fake home containing a synthetic credential marker, test both online modes and the offline mode, and simulate a browser denial over local loopback. [Broker tests](isolated/test_broker.py) check message filtering, allowed origins, prompts and registration. [Identity tests](isolated/test_identity.py) use temporary signing keys and fake service responses. [Wallet](isolated/test_wallet.py) and [plan](isolated/test_plan.py) tests mock the corresponding services. None requires your real credentials.

```sh
git diff --check cb284a88fc5c57250c62a48f1bab03c9db11e91e HEAD
git diff --name-status cb284a88fc5c57250c62a48f1bab03c9db11e91e HEAD
git grep -nE 'auth\.json|CODEX_HOME|OPENAI_API_KEY|FREEFALL_ACCESS_TOKEN|backend-api|\.codex' -- freefall-isolated isolated/*.py src/main.rs src/lib.rs src/protocol.rs
/usr/bin/python3 -IB -m unittest discover -s isolated -v
./freefall-isolated --doctor
```

Matches in the synthetic sandbox test are expected. A clean search alone cannot establish safety. Inspect the code that runs on the host as well as the worker. Verify an unchanged checkout with `git status --short`.

## Provider references

- [Open-source client registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [Host identifiers and account registration](https://developers.openai.com/siwc/token-sharing-open-source)
- [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [Open-source interface limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
