"""Trusted KDE host interface. Keep browser, wallet and worker messages narrow."""
import json
import os
import re
import resource
import signal
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from sandbox import IsolationError, demo, worker
from wallet import Wallet, WalletError

HELP = """Freefall Isolated  •  Linux / KDE Wayland
  --doctor   Test the worker boundary offline, without opening your wallet
  --login    Continue with ChatGPT and check available models (no prompt)
  --ask      Continue with ChatGPT and send one typed question using your plan
  --forget-registration   Forget the account mapping and keep the host ID
  --demo     Run the optional offline Wayland overlay
Every online command requires browser authorization. No live Skydive sessions."""
SCOPE = "openid profile email resource.invoke chatgpt.tokens.use.direct"


class BrokerError(RuntimeError):
    pass


def require(condition):
    if not condition:
        raise BrokerError("Invalid registration or unexpected worker message. Stopped.")


def validate(record):
    require(type(record) is dict and set(record) in (
        {"host_id"}, {"host_id", "client_id", "sub"}))
    host = uuid.UUID(record["host_id"])
    require(host.version == 4 and host.urn == record["host_id"])
    if "client_id" in record:
        require(re.fullmatch(r"oaiapp_[A-Za-z0-9_-]{1,256}", record["client_id"]))
        require(re.fullmatch(r"[!-~]{1,255}", record["sub"]))


def open_browser(url, record):
    # This is the sole URL that a worker can ask the host to open.
    require(isinstance(url, str) and len(url) < 4096 and re.fullmatch(r"[!-~]+", url))
    parts = urlsplit(url)
    require(parts.scheme == "https" and parts.netloc == "auth.openai.com"
            and parts.path == "/api/accounts/authorize" and not parts.fragment)
    pairs = parse_qsl(parts.query, strict_parsing=True, keep_blank_values=True, max_num_fields=11)
    fields = dict(pairs)
    required = dict(client_id=record.get("client_id", "dynamic_agent_client"),
                    ext_agent_host_id=record["host_id"], response_type="code", scope=SCOPE,
                    resource="https://api.openai.com/v1", code_challenge_method="S256")
    if "client_id" not in record:
        required["agent_name_hint"] = "Freefall Isolated"
    require(len(pairs) == len(fields) and set(fields) == set(required) | {
        "state", "nonce", "code_challenge", "redirect_uri"})
    require(all(fields[k] == v for k, v in required.items()))
    for key in ("state", "nonce", "code_challenge"):
        require(re.fullmatch(r"[A-Za-z0-9_-]{43}", fields[key]))
    port = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{3,4})/auth/callback", fields["redirect_uri"])
    require(port and 1024 <= int(port[1]) <= 65535)
    result = subprocess.run(
        ["/usr/bin/xdg-open", url], cwd="/", stdin=subprocess.DEVNULL, close_fds=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    if result.returncode:
        raise BrokerError("Cannot open the system browser. Check the KDE default browser.")


def receive(proc, name):
    line = proc.stdout.readline(160001)
    if not line:
        raise BrokerError("Worker unavailable. Verify bubblewrap, libseccomp and Python cryptography.")
    require(len(line) <= 160000 and line.endswith(b"\n"))
    event = json.loads(line)
    if event == {"error": "login"}:
        raise BrokerError("Sign-in was cancelled, timed out, denied, or could not be verified.")
    if event == {"error": "plan"}:
        raise BrokerError("Sign-in verified, but the ChatGPT plan request failed.")
    require(type(event) is dict and set(event) == {name})
    return event[name]


def send(proc, message):
    proc.stdin.write(json.dumps(message, ensure_ascii=True).encode("ascii") + b"\n")
    proc.stdin.flush()


def online(proc, mode):
    wallet = Wallet()
    record = wallet.read()
    if record is None:
        record = {"host_id": uuid.uuid4().urn}
        wallet.write(record)
    validate(record)
    print("Continue with ChatGPT in your browser. Verify auth.openai.com and Freefall Isolated.",
          flush=True)
    send(proc, record)
    open_browser(receive(proc, "url"), record)
    issued = receive(proc, "registration")
    require(type(issued) is dict and set(issued) == {"client_id", "sub"})
    updated = dict(issued, host_id=record["host_id"])
    validate(updated)
    if "client_id" in record:
        require(updated == record)
    else:
        wallet.write(updated)
    if mode == "--login":
        send(proc, {"catalog": True})
        count = receive(proc, "models")
        require(type(count) is int and 0 <= count < 100000)
        print(f"Sign-in verified. Visible models  {count}. No prompt sent.")
    else:
        print("Send one line to the first available model using your ChatGPT plan. "
              "Press Enter to cancel. Keep passwords and tokens out of your question.")
        question = input("Question > ")
        if not question.strip():
            raise BrokerError("Cancelled. No prompt sent.")
        if len(question) > 12000:
            raise BrokerError("Question exceeds 12,000 characters. No prompt sent.")
        send(proc, {"question": question})
        answer = receive(proc, "answer")
        require(isinstance(answer, str) and 0 < len(answer) <= 12000
                and all(ch.isprintable() or ch == "\n" for ch in answer))
        print(answer)


def run(args):
    if args in ([], ["--help"], ["-h"]):
        print(HELP)
        return
    if len(args) != 1 or args[0] not in ("--doctor", "--probe", "--demo",
                                       "--login", "--forget-registration", "--ask"):
        raise BrokerError("Unsupported arguments. Run ./freefall-isolated --help.")
    mode = "--doctor" if args[0] == "--probe" else args[0]
    if mode == "--forget-registration":
        wallet = Wallet()
        record = wallet.read()
        if record is not None:
            validate(record)
            wallet.write({"host_id": record["host_id"]})
        print("Forgot the local account mapping. Revoke access separately in ChatGPT.")
        return
    if mode == "--demo":
        demo()
        return
    if mode == "--ask" and not sys.stdin.isatty():
        raise BrokerError("Type your question in a terminal. Piped input is disabled.")
    signal.alarm(900)
    with worker(mode) as proc:
        try:
            if mode == "--doctor":
                require(receive(proc, "offline") is True)
                print("Worker checks passed. Private home, restricted files and blocked sockets.")
                for tool in ("kwallet-query", "gdbus", "xdg-open"):
                    print(tool, "found" if os.access("/usr/bin/" + tool, os.X_OK) else "missing")
                print("No login, wallet read, network request or desktop sharing.")
            else:
                online(proc, mode)
            require(proc.wait(timeout=5) == 0)
        finally:
            if proc.poll() is None:
                proc.kill()
            signal.alarm(0)


def main():
    try:
        os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        run(sys.argv[1:])
        return 0
    except (BrokerError, WalletError, IsolationError) as err:
        print(str(err), file=sys.stderr)
    except (KeyboardInterrupt, EOFError):
        print("Cancelled.", file=sys.stderr)
    except Exception:
        print("Stopped. Check the installation and dedicated wallet record.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
