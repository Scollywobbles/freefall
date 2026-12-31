"""The only networked process. No wallet, browser command or desktop access."""
import json
import os
import socket
import sys

if __name__ == "__main__":
    sys.path.insert(0, "/app")

import identity
import plan


def send(**fields):
    print(json.dumps(fields, ensure_ascii=True, allow_nan=False), flush=True)


def receive():
    line = sys.stdin.buffer.readline(160001)
    if not line.endswith(b"\n") or len(line) > 160000:
        raise ValueError
    return json.loads(line)


def check(online):
    # Never inspect a host credential path. Check the worker's own view.
    if (os.environ.get("HOME") != "/tmp/home" or os.listdir("/tmp/home")
            or set(os.environ) - {"HOME", "LANG", "PATH", "PWD", "SSL_CERT_FILE", "LC_CTYPE"}
            or any(os.path.exists(p) for p in ("/home", "/root", "/run", "/var/home", "/mnt"))
            or set(os.listdir("/app")) != ({"identity.py", "plan.py", "worker.py"}
                                          | ({"ca.pem"} if online else set()))):
        raise RuntimeError
    for family in ([socket.AF_UNIX] if online else [socket.AF_UNIX, socket.AF_INET, socket.AF_INET6]):
        try:
            with socket.socket(family, socket.SOCK_STREAM):
                raise RuntimeError
        except PermissionError:
            pass


def run(mode):
    check(mode != "--doctor")
    if mode == "--doctor":
        send(offline=True)
        return
    if mode not in ("--login", "--ask"):
        raise ValueError
    record = receive()
    previous = None if "client_id" not in record else record
    session = identity.login(record["host_id"], previous, lambda url: send(url=url))
    # Allowlist registration fields. Neither the tokens nor the session map
    # may cross back into the host broker, including during an error.
    send(registration={"client_id": session["client_id"], "sub": session["sub"]})
    command = receive()
    if mode == "--login" and command == {"catalog": True}:
        send(models=plan.count_models(session))
    elif mode == "--ask" and set(command) == {"question"}:
        send(answer=plan.ask(session, command["question"]))
    else:
        raise ValueError


if __name__ == "__main__":
    try:
        run(sys.argv[1])
    except identity.LoginError:
        send(error="login")
        sys.exit(1)
    except plan.PlanError:
        send(error="plan")
        sys.exit(1)
    except Exception:
        sys.exit(1)  # Never emit tracebacks or provider responses.
