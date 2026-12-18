#!/usr/bin/env python2
from __future__ import print_function
import binascii
import ctypes
import errno
import os
import signal
import sys
import time

PTRACE_CONT = 7
PTRACE_GETREGS = 12
PTRACE_SETREGS = 13
PTRACE_ATTACH = 16
PTRACE_DETACH = 17
PTRACE_SYSCALL = 24

SYS_MMAP2 = 192
SYS_MUNMAP = 91

PROT_READ = 1
PROT_WRITE = 2
PROT_EXEC = 4
MAP_PRIVATE = 2
MAP_FIXED = 0x10
MAP_ANONYMOUS = 0x20

_libc = None


class UserRegs(ctypes.Structure):
    _fields_ = [("uregs", ctypes.c_ulong * 18)]


def libc():
    global _libc
    if _libc is None:
        _libc = ctypes.CDLL(None, use_errno=True)
        _libc.ptrace.restype = ctypes.c_long
        _libc.ptrace.argtypes = [
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
    return _libc


def die(message):
    print("error: %s" % message, file=sys.stderr)
    raise SystemExit(1)


def ptrace(req, tid, addr=0, data=0):
    ctypes.set_errno(0)
    if isinstance(data, ctypes.Structure):
        data = ctypes.cast(ctypes.byref(data), ctypes.c_void_p)
    else:
        data = ctypes.c_void_p(data)
    ret = libc().ptrace(req, tid, ctypes.c_void_p(addr), data)
    if ret == -1:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    return ret


def read_file(path):
    with open(path, "rb") as fh:
        return fh.read()


def read_cave(path, offset, size):
    with open(path, "rb") as fh:
        fh.seek(offset)
        data = fh.read(size)
    if len(data) != size:
        raise ValueError("short cave read from %s" % path)
    return data


def parse_manifest(raw):
    cave = None
    sites = []
    calls = []
    seen = set()
    for line in raw.split(b"\n"):
        if not line:
            continue
        if b"\r" in line:
            raise ValueError("carriage return in patch manifest")
        parts = line.split(b"|")
        if parts[0] == b"cave" and len(parts) == 4:
            if cave is not None:
                raise ValueError("duplicate cave in patch manifest")
            cave = (int(parts[1], 0), int(parts[2], 0), int(parts[3], 0))
        elif parts[0] == b"site" and len(parts) == 4:
            va = int(parts[1], 0)
            old = binascii.unhexlify(parts[2])
            new = binascii.unhexlify(parts[3])
            if not old or len(old) != len(new):
                raise ValueError("invalid patch bytes at 0x%x" % va)
            if va in seen:
                raise ValueError("duplicate patch site 0x%x" % va)
            seen.add(va)
            sites.append((va, old, new))
        elif parts[0] == b"call" and len(parts) == 5:
            func = int(parts[1], 0)
            arg = int(parts[2], 0)
            undo_func = int(parts[3], 0)
            undo_arg = int(parts[4], 0)
            if func <= 0 or func > 0xffffffff or arg < 0 or arg > 0xffffffff:
                raise ValueError("invalid call in patch manifest")
            if undo_func == 0 and undo_arg == 0:
                undo = None
            elif undo_func <= 0 or undo_func > 0xffffffff or undo_arg < 0 or undo_arg > 0xffffffff:
                raise ValueError("invalid call in patch manifest")
            else:
                undo = (undo_func, undo_arg)
            calls.append((func, arg, undo))
        else:
            raise ValueError("invalid patch manifest line")
    if cave is None or cave[0] <= 0 or cave[1] <= 0 or cave[2] <= 0:
        raise ValueError("patch manifest has no cave")
    if cave[0] % 0x1000:
        raise ValueError("cave address is not page aligned")
    if not sites:
        raise ValueError("patch manifest has no sites")
    if not calls:
        raise ValueError("patch manifest has no calls")
    return cave, sites, calls


def read_mem(pid, addr, size):
    fd = os.open("/proc/%d/mem" % pid, os.O_RDONLY)
    try:
        out = bytearray()
        os.lseek(fd, addr, os.SEEK_SET)
        while len(out) < size:
            chunk = os.read(fd, size - len(out))
            if not chunk:
                break
            out.extend(chunk)
        return bytes(out)
    finally:
        os.close(fd)


def write_mem(pid, addr, data):
    fd = os.open("/proc/%d/mem" % pid, os.O_RDWR)
    try:
        os.lseek(fd, addr, os.SEEK_SET)
        pos = 0
        while pos < len(data):
            n = os.write(fd, data[pos:])
            if n <= 0:
                raise OSError(errno.EIO, "short write at 0x%x" % (addr + pos))
            pos += n
    finally:
        os.close(fd)


def maps(pid):
    out = []
    with open("/proc/%d/maps" % pid, "r") as fh:
        for line in fh:
            parts = line.split(None, 5)
            if len(parts) < 2:
                continue
            a, b = parts[0].split("-")
            path = parts[5].strip() if len(parts) == 6 else ""
            out.append((int(a, 16), int(b, 16), parts[1], path))
    return out


def mapping_covers(pid, start, end):
    for lo, hi, perms, _path in maps(pid):
        if lo <= start and hi >= end:
            return "x" in perms
    return False


def ranges_overlap(pid, start, end):
    for lo, hi, _perms, _path in maps(pid):
        if lo < end and start < hi:
            return True
    return False


def find_tvpid(target):
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            if os.readlink("/proc/%s/exe" % name) == target:
                return int(name)
        except OSError:
            pass
    return 0


def find_svc_gadget(pid):
    for lo, hi, perms, path in maps(pid):
        if "x" not in perms or "libc" not in path:
            continue
        size = min(hi - lo, 0x180000)
        data = read_mem(pid, lo, size)
        pos = 0
        while True:
            pos = data.find(b"\x00\x00\x00\xef", pos)
            if pos < 0:
                break
            addr = lo + pos
            if addr % 4 == 0:
                return addr
            pos += 1
    raise RuntimeError("no ARM svc #0 gadget found in libc")


def wait_stop(tid):
    while True:
        _pid, status = os.waitpid(tid, 0)
        if os.WIFEXITED(status) or os.WIFSIGNALED(status):
            raise RuntimeError("target exited during ptrace (status=0x%x)" % status)
        if os.WIFSTOPPED(status):
            return os.WSTOPSIG(status)


def syscall_stop(tid, nr, stage):
    for _ in range(8):
        ptrace(PTRACE_SYSCALL, tid, 0, 0)
        sig = wait_stop(tid)
        if sig == signal.SIGTRAP:
            return
        if sig == signal.SIGSTOP:
            continue
        raise RuntimeError("unexpected stop %d %s syscall %d" % (sig, stage, nr))
    raise RuntimeError("too many stops %s syscall %d" % (stage, nr))


def call_syscall(tid, orig, svc_addr, nr, args):
    regs = UserRegs()
    ctypes.memmove(ctypes.byref(regs), ctypes.byref(orig), ctypes.sizeof(UserRegs))
    for index, value in enumerate(args):
        regs.uregs[index] = value & 0xffffffff
    regs.uregs[7] = nr & 0xffffffff
    regs.uregs[15] = svc_addr & ~1
    regs.uregs[16] &= ~0x20
    ptrace(PTRACE_SETREGS, tid, 0, regs)
    syscall_stop(tid, nr, "entering")
    syscall_stop(tid, nr, "leaving")
    regs_out = UserRegs()
    ptrace(PTRACE_GETREGS, tid, 0, regs_out)
    ret = int(regs_out.uregs[0])
    if ret >= 0x80000000:
        ret -= 0x100000000
    return ret


def all_tasks_stopped(pid):
    try:
        tasks = os.listdir("/proc/%d/task" % pid)
    except OSError:
        return False
    if not tasks:
        return False
    for tid in tasks:
        try:
            with open("/proc/%d/task/%s/status" % (pid, tid), "r") as fh:
                for line in fh:
                    if line.startswith("State:"):
                        if line.split(None, 1)[1][:1] not in ("T", "t"):
                            return False
                        break
                else:
                    return False
        except IOError:
            return False
    return True


def stop_process(pid):
    os.kill(pid, signal.SIGSTOP)
    try:
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if all_tasks_stopped(pid):
                return
            time.sleep(0.02)
        raise RuntimeError("process did not stop")
    except BaseException:
        try:
            os.kill(pid, signal.SIGCONT)
        except BaseException:
            pass
        raise


def attach(pid):
    stop_process(pid)
    attached = False
    try:
        ptrace(PTRACE_ATTACH, pid)
        attached = True
        sig = wait_stop(pid)
        if sig != signal.SIGSTOP:
            raise RuntimeError("unexpected attach stop %d" % sig)
        orig = UserRegs()
        ptrace(PTRACE_GETREGS, pid, 0, orig)
        return orig
    except BaseException:
        if attached:
            try:
                ptrace(PTRACE_DETACH, pid, 0, 0)
            except BaseException:
                pass
        try:
            os.kill(pid, signal.SIGCONT)
        except BaseException:
            pass
        raise


def detach(pid, orig):
    try:
        ptrace(PTRACE_SETREGS, pid, 0, orig)
    finally:
        try:
            ptrace(PTRACE_DETACH, pid, 0, 0)
        finally:
            os.kill(pid, signal.SIGCONT)


def call_function(pid, func, arg):
    ptrace(PTRACE_ATTACH, pid)
    orig = None
    try:
        sig = wait_stop(pid)
        if sig != signal.SIGSTOP:
            raise RuntimeError("unexpected attach stop %d" % sig)
        saved = UserRegs()
        ptrace(PTRACE_GETREGS, pid, 0, saved)
        orig = saved
        regs = UserRegs()
        ctypes.memmove(ctypes.byref(regs), ctypes.byref(orig), ctypes.sizeof(UserRegs))
        regs.uregs[0] = arg & 0xffffffff
        regs.uregs[14] = 0
        regs.uregs[15] = func & ~1
        if func & 1:
            regs.uregs[16] |= 0x20
        else:
            regs.uregs[16] &= ~0x20
        ptrace(PTRACE_SETREGS, pid, 0, regs)
        ptrace(PTRACE_CONT, pid, 0, 0)
        sig = wait_stop(pid)
        out = UserRegs()
        ptrace(PTRACE_GETREGS, pid, 0, out)
        if sig not in (signal.SIGSEGV, signal.SIGBUS) or out.uregs[15] != 0:
            raise RuntimeError(
                "unexpected stop %d at 0x%x from call 0x%x" % (sig, out.uregs[15], func)
            )
    finally:
        if orig is not None:
            try:
                ptrace(PTRACE_SETREGS, pid, 0, orig)
            except OSError:
                pass
        try:
            ptrace(PTRACE_DETACH, pid, 0, 0)
        except OSError:
            pass


def check_state(pid, target, cave_addr, cave, sites):
    try:
        if os.readlink("/proc/%d/exe" % pid) != target:
            return False
        if not mapping_covers(pid, cave_addr, cave_addr + len(cave)):
            return False
        if read_mem(pid, cave_addr, len(cave)) != cave:
            return False
        for va, _old, new in sites:
            if read_mem(pid, va, len(new)) != new:
                return False
        return True
    except (OSError, IOError):
        return False


def _error_text(exc):
    text = str(exc)
    if text:
        return "%s: %s" % (type(exc).__name__, text)
    return type(exc).__name__


def _rollback_error(exc, failures):
    if not failures:
        return None
    return RuntimeError(
        "rollback failed: %s (original error: %s)"
        % ("; ".join(failures), _error_text(exc))
    )


def _restore_site(pid, va, old):
    write_mem(pid, va, old)
    if read_mem(pid, va, len(old)) != old:
        raise RuntimeError("site restore verify failed at 0x%x" % va)


def _unmap_cave(pid, orig, svc, cave_addr, cave_len):
    ret = call_syscall(pid, orig, svc, SYS_MUNMAP, [cave_addr, cave_len])
    if ret != 0:
        raise RuntimeError("munmap returned 0x%x" % (ret & 0xffffffff))
    if ranges_overlap(pid, cave_addr, cave_addr + cave_len):
        raise RuntimeError("cave is still mapped after munmap")


def _apply_attached_undo(pid, orig, cave_addr, cave_len, action):
    if action[0] == "restore":
        _restore_site(pid, action[1], action[2])
    elif action[0] == "unmap":
        _unmap_cave(pid, orig, action[1], cave_addr, cave_len)
    else:
        raise RuntimeError("unexpected undo action %s" % action[0])


def _rollback_attached(pid, orig, cave_addr, cave_len, undo):
    errors = []
    for action in reversed(undo):
        if action[0] == "unmap" and errors:
            errors.append("unmap skipped: cave left mapped after earlier rollback failure")
            continue
        try:
            _apply_attached_undo(pid, orig, cave_addr, cave_len, action)
        except BaseException as exc:
            errors.append("%s: %s" % (action[0], _error_text(exc)))
    return errors


def _rollback_resumed(pid, cave_addr, cave_len, undo):
    errors = []
    pending = []
    for action in reversed(undo):
        if action[0] == "call":
            try:
                call_function(pid, action[1], action[2])
            except BaseException as exc:
                errors.append("undo call 0x%x: %s" % (action[1], _error_text(exc)))
        else:
            pending.append(action)
    if pending:
        try:
            orig = attach(pid)
        except BaseException as exc:
            errors.append("reattach for rollback: %s" % _error_text(exc))
            return errors
        try:
            for action in pending:
                if action[0] == "unmap" and errors:
                    errors.append(
                        "unmap skipped: cave left mapped after earlier rollback failure"
                    )
                    continue
                try:
                    _apply_attached_undo(pid, orig, cave_addr, cave_len, action)
                except BaseException as exc:
                    errors.append("%s: %s" % (action[0], _error_text(exc)))
        finally:
            try:
                detach(pid, orig)
            except BaseException as exc:
                errors.append("detach after rollback: %s" % _error_text(exc))
    return errors


def ensure_patch(pid, target, cave_addr, cave, sites, calls):
    if check_state(pid, target, cave_addr, cave, sites):
        print("already patched pid=%d" % pid)
        return
    if os.readlink("/proc/%d/exe" % pid) != target:
        raise RuntimeError("pid %d is not %s" % (pid, target))
    orig = attach(pid)
    undo = []
    try:
        svc = find_svc_gadget(pid)
        if ranges_overlap(pid, cave_addr, cave_addr + len(cave)):
            raise RuntimeError("cave address 0x%x is already mapped" % cave_addr)
        for va, old, _new in sites:
            got = read_mem(pid, va, len(old))
            if got != old:
                raise RuntimeError("unexpected bytes at 0x%x" % va)
        undo.append(("unmap", svc))
        ret = call_syscall(
            pid,
            orig,
            svc,
            SYS_MMAP2,
            [
                cave_addr,
                len(cave),
                PROT_READ | PROT_WRITE | PROT_EXEC,
                MAP_PRIVATE | MAP_FIXED | MAP_ANONYMOUS,
                0xffffffff,
                0,
            ],
        )
        if (ret & 0xffffffff) != cave_addr:
            raise RuntimeError("mmap2 returned 0x%x" % (ret & 0xffffffff))
        write_mem(pid, cave_addr, cave)
        if read_mem(pid, cave_addr, len(cave)) != cave:
            raise RuntimeError("cave write verify failed")
        for va, old, new in sites:
            undo.append(("restore", va, old))
            write_mem(pid, va, new)
            if read_mem(pid, va, len(new)) != new:
                raise RuntimeError("patch write verify failed at 0x%x" % va)
    except BaseException as exc:
        failures = _rollback_attached(pid, orig, cave_addr, len(cave), undo)
        try:
            detach(pid, orig)
        except BaseException as detach_exc:
            failures.append("detach after rollback: %s" % _error_text(detach_exc))
        error = _rollback_error(exc, failures)
        if error is not None:
            raise error
        raise
    try:
        detach(pid, orig)
    except BaseException as exc:
        failures = _rollback_resumed(pid, cave_addr, len(cave), undo)
        error = _rollback_error(exc, failures)
        if error is not None:
            raise error
        raise
    try:
        for func, arg, undo_call in calls:
            if undo_call is not None:
                undo.append(("call", undo_call[0], undo_call[1]))
            call_function(pid, func, arg)
        if not check_state(pid, target, cave_addr, cave, sites):
            raise RuntimeError("live patch did not verify after resume")
    except BaseException as exc:
        failures = _rollback_resumed(pid, cave_addr, len(cave), undo)
        error = _rollback_error(exc, failures)
        if error is not None:
            raise error
        raise
    print("patched pid=%d cave=0x%x" % (pid, cave_addr))


def main():
    args = sys.argv[1:]
    if len(args) != 4 or args[0] not in ("check", "ensure"):
        die("usage: tvservice_inject.py check|ensure PATCHED_BINARY TARGET MANIFEST")
    mode, patched, target, manifest_path = args
    raw = read_file(manifest_path)
    (cave_addr, cave_offset, cave_size), sites, calls = parse_manifest(raw)
    cave = read_cave(patched, cave_offset, cave_size)
    pid = find_tvpid(target)
    if not pid:
        print("tvservice is not running", file=sys.stderr)
        raise SystemExit(1)
    if mode == "check":
        if check_state(pid, target, cave_addr, cave, sites):
            print("patched pid=%d" % pid)
            raise SystemExit(0)
        print("not patched pid=%d" % pid, file=sys.stderr)
        raise SystemExit(1)
    ensure_patch(pid, target, cave_addr, cave, sites, calls)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        die(str(exc))
