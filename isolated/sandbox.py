"""Linux filesystem, process and socket boundaries for Freefall Isolated."""
import ctypes as c
import errno
import os
import re
import socket
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
PYTHON = "/usr/bin/python3"


class IsolationError(RuntimeError):
    pass


class _Comparison(c.Structure):
    _fields_ = (("arg", c.c_uint), ("op", c.c_int),
                ("value", c.c_uint64), ("extra", c.c_uint64))


def _filter(fd, online):
    """Export a filter for bwrap before it starts the worker or imports its code."""
    lib = c.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [c.c_uint32]
    lib.seccomp_init.restype = c.c_void_p
    lib.seccomp_release.argtypes = [c.c_void_p]
    lib.seccomp_release.restype = None
    lib.seccomp_syscall_resolve_name.argtypes = [c.c_char_p]
    lib.seccomp_rule_add_array.argtypes = [
        c.c_void_p, c.c_uint32, c.c_int, c.c_uint, c.POINTER(_Comparison)]
    lib.seccomp_export_bpf.argtypes = [c.c_void_p, c.c_int]
    allow, deny = 0x7fff0000, 0x00050000 | errno.EPERM  # SCMP_ACT_ALLOW / ERRNO
    ctx = lib.seccomp_init(allow)
    if not ctx:
        raise IsolationError("Could not prepare syscall filter.")

    def block(name, condition=None):
        nr = lib.seccomp_syscall_resolve_name(name.encode("ascii"))
        if nr < 0 or lib.seccomp_rule_add_array(
                ctx, deny, nr, int(condition is not None),
                None if condition is None else c.byref(condition)) != 0:
            raise IsolationError("Could not restrict worker syscalls.")

    try:
        for name in ("keyctl", "add_key", "request_key", "ptrace", "io_uring_setup",
                     "process_vm_readv", "process_vm_writev", "pidfd_getfd", "setns"):
            block(name)
        if online:
            # The OAuth callback needs host loopback. Disallow Unix sockets
            # (including abstract addresses), packet sockets and other families.
            # SCMP_CMP_EQ = 4. Cover all 32-bit family values except IPv4/IPv6.
            for family in range(socket.AF_INET6 + 1):
                if family not in (socket.AF_INET, socket.AF_INET6):
                    block("socket", _Comparison(0, 4, family, 0))
            block("socket", _Comparison(0, 6, socket.AF_INET6, 0))  # SCMP_CMP_GT
        else:
            block("socket")
        if lib.seccomp_export_bpf(ctx, fd) != 0:
            raise IsolationError("Could not install worker policy.")
        os.lseek(fd, 0, os.SEEK_SET)
    finally:
        lib.seccomp_release(ctx)


def _base():
    return [
        "/usr/bin/bwrap", "--die-with-parent", "--new-session",
        "--unshare-user", "--disable-userns", "--unshare-pid", "--unshare-uts",
        "--unshare-ipc", "--cap-drop", "ALL", "--clearenv",
        "--ro-bind", "/usr/lib", "/usr/lib", "--ro-bind", "/usr/lib64", "/usr/lib64",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--dir", "/tmp/home", "--dir", "/app", "--chdir", "/app",
        "--setenv", "HOME", "/tmp/home", "--setenv", "LANG", "C.UTF-8",
        "--setenv", "PATH", "/usr/bin",
    ]


def worker(mode):
    if mode not in ("--doctor", "--login", "--ask"):
        raise IsolationError("Unknown action.")
    online = mode != "--doctor"
    args = _base() + ["--ro-bind", PYTHON, PYTHON]
    for name in ("identity.py", "plan.py", "worker.py"):
        path = HERE / name
        if not path.is_file() or path.is_symlink():
            raise IsolationError("Missing or invalid worker source.")
        args += ["--ro-bind", str(path), "/app/" + name]
    if online:
        for name in ("resolv.conf", "hosts", "nsswitch.conf"):
            path = "/etc/" + name
            if os.path.exists(path):
                args += ["--ro-bind", path, path]
        for ca in ("/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/certs/ca-certificates.crt"):
            if os.path.isfile(ca):
                args += ["--ro-bind", ca, "/app/ca.pem", "--setenv", "SSL_CERT_FILE", "/app/ca.pem"]
                break
        else:
            raise IsolationError("Missing system TLS certificate bundle.")
    fd = os.memfd_create("worker-policy", os.MFD_CLOEXEC)
    try:
        _filter(fd, online)
        args += ["--seccomp", str(fd), "--", PYTHON, "-IB", "/app/worker.py", mode]
        return subprocess.Popen(
            args, cwd="/", env={}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, close_fds=True, pass_fds=(fd,))
    finally:
        os.close(fd)


def demo():
    # Only the offline renderer gets a display socket. No host network, bus,
    # PipeWire, X11 or other runtime-directory files are mounted.
    name = os.environ.get("WAYLAND_DISPLAY", "")
    path = Path("/run/user") / str(os.getuid()) / name
    binary = HERE.parent / "target/release/freefall"
    if (not re.fullmatch(r"wayland-[0-9]+", name) or not path.is_socket()
            or path.is_symlink() or path.stat().st_uid != os.getuid()):
        raise IsolationError("Expected a local Wayland display owned by you.")
    if not binary.is_file() or binary.is_symlink():
        raise IsolationError("Build the optional offline demo first.")
    args = _base() + [
        "--unshare-net", "--ro-bind", str(binary), "/app/demo",
        "--ro-bind", str(path), "/tmp/wayland-0",
        "--setenv", "WAYLAND_DISPLAY", "wayland-0",
        "--setenv", "XDG_RUNTIME_DIR", "/tmp",
        "--ro-bind-try", "/usr/share/fonts", "/usr/share/fonts",
        "--ro-bind-try", "/etc/fonts", "/etc/fonts",
        "--", "/app/demo", "--demo",
    ]
    if subprocess.run(args, stdin=subprocess.DEVNULL, cwd="/", env={},
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        raise IsolationError("Isolated overlay demo failed.")
