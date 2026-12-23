"""sys_snapshot.py - One-shot cross-platform system snapshot.

Purpose: print a concise snapshot of the machine (system, CPU, memory,
    disks, top processes, network interfaces, GPU, boot time / uptime).
    Optionally emit JSON (--json), save to a file (--save), pick which
    sections to collect (--only), and compare against an older saved
    snapshot (--compare) to see what changed, including reboots.

Usage:
    python sys_snapshot.py
    python sys_snapshot.py --json --save snapshot.json
    python sys_snapshot.py --only cpu,memory,disks
    python sys_snapshot.py --compare snapshot.json

Platform: Windows + Linux + macOS. psutil is optional (richer numbers
    when present); without it the script degrades to stdlib shims and
    marks unavailable fields as SKIP instead of crashing.
"""
import argparse
import datetime
import getpass
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

__version__ = "2.0.0"

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    psutil = None
    HAS_PSUTIL = False

SECTIONS = ("system", "cpu", "memory", "disks", "processes",
            "network", "gpu")


def cpu_model():
    if platform.system() == "Windows":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System"
                                r"\CentralProcessor\0") as k:
                return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    elif platform.system() == "Darwin":  # macOS: sysctl brand string
        try:
            r = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"],
                               capture_output=True, text=True, timeout=10)
            if r.stdout.strip():
                return r.stdout.strip()
        except OSError:
            pass
    else:  # Linux: first "model name" in /proc/cpuinfo
        try:
            with open("/proc/cpuinfo", encoding="utf-8",
                      errors="ignore") as f:
                for line in f:
                    if line.startswith("model name"):
                        return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine() or "SKIP:unknown"


def human_uptime(seconds):
    seconds = int(seconds)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    if days:
        return "%dd %dh %dm" % (days, hours, minutes)
    if hours:
        return "%dh %dm" % (hours, minutes)
    return "%dm" % minutes


def section_system():
    out = {"os": "%s %s (%s)" % (platform.system(), platform.release(),
                                 platform.version()),
           "hostname": platform.node(),
           "python": platform.python_version(),
           "user": getpass.getuser()}
    boot = None
    if HAS_PSUTIL:
        try:
            boot = psutil.boot_time()
        except Exception:
            boot = None
    if boot is None and platform.system() == "Linux":
        try:
            with open("/proc/uptime", encoding="utf-8") as f:
                boot = time.time() - float(f.read().split()[0])
        except (OSError, ValueError, IndexError):
            boot = None
    if boot is None:
        out["boot_time"] = "SKIP:unavailable"
        out["uptime"] = "SKIP:unavailable"
    else:
        out["boot_time"] = datetime.datetime.fromtimestamp(
            boot).isoformat(timespec="seconds")
        up = max(0.0, time.time() - boot)
        out["uptime_seconds"] = int(up)
        out["uptime"] = human_uptime(up)
    return out


def section_cpu():
    out = {"model": cpu_model(), "count": os.cpu_count(),
           "physical_count": None}
    if HAS_PSUTIL:
        try:
            out["physical_count"] = psutil.cpu_count(logical=False)
        except Exception:
            pass
        try:
            out["percent"] = psutil.cpu_percent(interval=0.5)
        except Exception:
            out["percent"] = "SKIP:error"
        try:
            per = psutil.cpu_percent(interval=0.1, percpu=True)
            out["percent_per_core"] = per
        except Exception:
            pass
    else:
        out["percent"] = "SKIP:no-psutil"
    try:
        load = os.getloadavg()
        out["load_1_5_15"] = [round(x, 2) for x in load]
    except (OSError, AttributeError):
        pass  # Windows has no load average; field stays absent.
    return out


def section_memory():
    out = {}
    if HAS_PSUTIL:
        try:
            m = psutil.virtual_memory()
            out["ram"] = {"total_gb": round(m.total / 1e9, 2),
                          "used_gb": round(m.used / 1e9, 2),
                          "available_gb": round(m.available / 1e9, 2),
                          "pct": m.percent}
        except Exception:
            out["ram"] = "SKIP:error"
        try:
            s = psutil.swap_memory()
            out["swap"] = {"total_gb": round(s.total / 1e9, 2),
                           "used_gb": round(s.used / 1e9, 2),
                           "pct": s.percent}
        except Exception:
            pass
        return out
    if platform.system() == "Linux":
        try:
            info = {}
            with open("/proc/meminfo", encoding="utf-8") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].endswith(":"):
                        info[parts[0][:-1]] = int(parts[1])  # KiB
            total = info.get("MemTotal", 0) * 1024
            avail = info.get("MemAvailable", 0) * 1024
            if total:
                out["ram"] = {
                    "total_gb": round(total / 1e9, 2),
                    "used_gb": round((total - avail) / 1e9, 2),
                    "available_gb": round(avail / 1e9, 2),
                    "pct": round((total - avail) / total * 100, 1)}
                return out
        except (OSError, ValueError):
            pass
    out["ram"] = "SKIP:no-psutil"
    return out


def section_disks():
    out = []
    if HAS_PSUTIL:
        try:
            for part in psutil.disk_partitions(all=False):
                try:
                    u = psutil.disk_usage(part.mountpoint)
                    out.append({"mount": part.mountpoint,
                                "device": part.device,
                                "fstype": part.fstype,
                                "total_gb": round(u.total / 1e9, 2),
                                "used_gb": round(u.used / 1e9, 2),
                                "free_gb": round(u.free / 1e9, 2),
                                "pct": u.percent})
                except OSError:
                    pass
            return out
        except Exception:
            pass
    # stdlib fallback: just the current drive.
    anchor = Path.cwd().anchor or "/"
    try:
        u = shutil.disk_usage(anchor)
        out.append({"mount": anchor, "device": "SKIP:no-psutil",
                    "fstype": "SKIP:no-psutil",
                    "total_gb": round(u.total / 1e9, 2),
                    "used_gb": round(u.used / 1e9, 2),
                    "free_gb": round(u.free / 1e9, 2),
                    "pct": round(u.used / u.total * 100, 1)})
    except OSError as e:
        out.append({"error": str(e)[:100]})
    return out


def section_processes(top_n=5, sort_by="cpu"):
    if not HAS_PSUTIL:
        print("SKIP: per-process stats need psutil", file=sys.stderr)
        return [{"note": "SKIP:no-psutil"}]
    try:
        procs = []
        for p in psutil.process_iter(["pid", "name"]):
            try:
                p.cpu_percent(interval=None)  # prime the counters
                procs.append(p)
            except Exception:
                pass
        time.sleep(0.25)
        rows = []
        for p in procs:
            try:
                rows.append({"cpu_pct": round(p.cpu_percent(interval=None), 1),
                             "mem_pct": round(p.memory_percent(), 1),
                             "pid": p.info["pid"],
                             "name": p.info.get("name") or "?"})
            except Exception:
                pass
        key = "mem_pct" if sort_by == "mem" else "cpu_pct"
        rows.sort(key=lambda r: r[key], reverse=True)
        return rows[:top_n]
    except Exception as e:
        return [{"error": str(e)[:100]}]


def section_network():
    if HAS_PSUTIL:
        try:
            stats = {}
            try:
                for name, st in psutil.net_if_stats().items():
                    stats[name] = st.isup
            except Exception:
                pass
            out = []
            for name, addrs in psutil.net_if_addrs().items():
                ipv4 = [a.address for a in addrs
                        if a.family == socket.AF_INET]
                if not ipv4:
                    continue
                out.append({"iface": name, "ipv4": ipv4,
                            "up": stats.get(name)})
            return out
        except Exception as e:
            return [{"error": str(e)[:100]}]
    # stdlib fallback: resolve the hostname's IPv4 addresses.
    try:
        ips = sorted({info[4][0] for info in
                      socket.getaddrinfo(socket.gethostname(), None,
                                         socket.AF_INET)})
        return [{"iface": "host", "ipv4": ips, "up": None}]
    except OSError as e:
        return [{"error": str(e)[:100]}]


def section_gpu():
    exe = shutil.which("nvidia-smi")
    if not exe:
        return [{"note": "SKIP:no-nvidia-smi"}]
    try:
        r = subprocess.run(
            [exe, "--query-gpu=name,utilization.gpu,memory.used,"
             "memory.total,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10)
        gpus = []
        for line in r.stdout.splitlines():
            parts = [x.strip() for x in line.split(",")]
            if len(parts) != 5:
                continue
            def num(x):
                try:
                    return float(x)
                except ValueError:
                    return None
            gpus.append({"name": parts[0], "util_pct": num(parts[1]),
                         "mem_used_mb": num(parts[2]),
                         "mem_total_mb": num(parts[3]),
                         "temp_c": num(parts[4])})
        return gpus or [{"note": "SKIP:no-gpu-found"}]
    except (OSError, subprocess.SubprocessError) as e:
        return [{"error": str(e)[:100]}]


def collect(sections=SECTIONS, top_n=5, sort_by="cpu"):
    snap = {"tool": "sys_snapshot", "version": __version__,
            "timestamp": datetime.datetime.now().astimezone().isoformat(
                timespec="seconds"),
            "psutil": HAS_PSUTIL}
    if "system" in sections:
        snap["system"] = section_system()
    if "cpu" in sections:
        snap["cpu"] = section_cpu()
    if "memory" in sections:
        snap["memory"] = section_memory()
    if "disks" in sections:
        snap["disks"] = section_disks()
    if "processes" in sections:
        snap["top_processes"] = section_processes(top_n, sort_by)
    if "network" in sections:
        snap["network"] = section_network()
    if "gpu" in sections:
        snap["gpu"] = section_gpu()
    return snap


def _pct_line(label, old, new):
    try:
        delta = round(float(new) - float(old), 1)
        arrow = "%+.1f" % delta
        return "  %s: %s%% -> %s%% (%s)" % (label, old, new, arrow)
    except (TypeError, ValueError):
        return "  %s: %s -> %s" % (label, old, new)


def compare(old):
    """Diff a saved snapshot (dict) against a fresh one. Returns lines."""
    new = collect()
    lines = ["== compare: %s -> %s ==" % (old.get("timestamp", "?"),
                                          new["timestamp"])]
    old_sys = old.get("system", {})
    new_sys = new.get("system", {})
    if old_sys.get("boot_time") != new_sys.get("boot_time"):
        lines.append("  REBOOTED since old snapshot (boot %s -> %s)" % (
            old_sys.get("boot_time", "?"), new_sys.get("boot_time", "?")))
    else:
        lines.append("  no reboot since old snapshot")
    old_cpu = old.get("cpu", {}).get("percent")
    new_cpu = new.get("cpu", {}).get("percent")
    if old_cpu is not None and new_cpu is not None and old_cpu != new_cpu:
        lines.append(_pct_line("CPU", old_cpu, new_cpu))
    old_ram = (old.get("memory", {}) or {}).get("ram")
    new_ram = (new.get("memory", {}) or {}).get("ram")
    if isinstance(old_ram, dict) and isinstance(new_ram, dict):
        lines.append(_pct_line("RAM", old_ram.get("pct"), new_ram.get("pct")))
    old_disks = {d.get("mount"): d for d in old.get("disks", [])
                 if isinstance(d, dict)}
    for d in new.get("disks", []):
        if not isinstance(d, dict) or "mount" not in d:
            continue
        od = old_disks.get(d["mount"])
        if od is None:
            lines.append("  disk %s: new mount (%.2f/%.2f GB, %s%%)" % (
                d["mount"], d.get("used_gb", 0), d.get("total_gb", 0),
                d.get("pct")))
        elif od.get("pct") != d.get("pct"):
            lines.append(_pct_line("disk %s" % d["mount"],
                                   od.get("pct"), d.get("pct")))
    old_top = {p.get("name") for p in old.get("top_processes", [])
               if isinstance(p, dict)}
    new_top = [p.get("name") for p in new.get("top_processes", [])
               if isinstance(p, dict) and "name" in p]
    fresh = [n for n in new_top if n not in old_top]
    if fresh:
        lines.append("  new in top processes: %s" % ", ".join(fresh))
    if len(lines) == 2 and lines[1].startswith("  no reboot"):
        lines.append("  no other tracked changes")
    return lines


def render_text(snap):
    lines = ["== sys_snapshot %s ==" % snap.get("timestamp", "")]
    sysd = snap.get("system")
    if sysd:
        lines.append("Host:      %s  (user %s, python %s)" % (
            sysd["hostname"], sysd["user"], sysd["python"]))
        lines.append("OS:        %s" % sysd["os"])
        lines.append("Boot:      %s  (up %s)" % (sysd["boot_time"],
                                                 sysd["uptime"]))
    cpu = snap.get("cpu")
    if cpu:
        pct = cpu.get("percent")
        pct_s = "%.1f%%" % pct if isinstance(pct, (int, float)) else str(pct)
        phys = cpu.get("physical_count")
        lines.append("CPU:       %s x%s%s (%s)" % (
            cpu["model"], cpu["count"],
            " [%s physical]" % phys if phys else "", pct_s))
        if cpu.get("percent_per_core"):
            lines.append("  per-core: %s" % " ".join(
                "%.0f" % x for x in cpu["percent_per_core"]))
        if cpu.get("load_1_5_15"):
            lines.append("  load 1/5/15: %s" % " / ".join(
                str(x) for x in cpu["load_1_5_15"]))
    mem = snap.get("memory")
    if mem:
        ram = mem.get("ram")
        if isinstance(ram, dict):
            lines.append("RAM:       %.2f/%.2f GB used (%s%%), %.2f GB free" % (
                ram["used_gb"], ram["total_gb"], ram["pct"],
                ram["available_gb"]))
        else:
            lines.append("RAM:       %s" % ram)
        swap = mem.get("swap")
        if isinstance(swap, dict) and swap["total_gb"]:
            lines.append("Swap:      %.2f/%.2f GB used (%s%%)" % (
                swap["used_gb"], swap["total_gb"], swap["pct"]))
    if "disks" in snap:
        lines.append("Disks:")
        for d in snap["disks"]:
            if "error" in d:
                lines.append("  ERR %s" % d["error"])
            else:
                lines.append("  %s [%s] %.2f/%.2f GB (%s%%)" % (
                    d["mount"], d["fstype"], d["used_gb"], d["total_gb"],
                    d["pct"]))
    if "top_processes" in snap:
        lines.append("Top processes:")
        for p in snap["top_processes"]:
            if "error" in p or "note" in p:
                lines.append("  %s" % (p.get("error") or p.get("note")))
            else:
                lines.append("  %5.1f%% cpu  %5.1f%% mem  pid=%s  %s" % (
                    p["cpu_pct"], p["mem_pct"], p["pid"], p["name"]))
    if "network" in snap:
        lines.append("Network:")
        for n in snap["network"]:
            if "error" in n:
                lines.append("  ERR %s" % n["error"])
            else:
                up = "" if n.get("up") is None else (
                    " up" if n["up"] else " DOWN")
                lines.append("  %s%s: %s" % (n["iface"], up,
                                              ", ".join(n["ipv4"])))
    if "gpu" in snap:
        lines.append("GPU:")
        for g in snap["gpu"]:
            if "error" in g or "note" in g:
                lines.append("  %s" % (g.get("error") or g.get("note")))
            else:
                lines.append("  %s: %s%% util, %s/%s MB, %s C" % (
                    g["name"], g["util_pct"], g["mem_used_mb"],
                    g["mem_total_mb"], g["temp_c"]))
    return "\n".join(lines)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="One-shot system snapshot")
    p.add_argument("--version", action="version",
                   version=f"%(prog)s {__version__}")
    p.add_argument("--json", action="store_true", help="Emit JSON")
    p.add_argument("--save", default="", help="Save output to FILE")
    p.add_argument("--only", default="",
                   help="Comma-separated sections to collect: "
                        + ",".join(SECTIONS))
    p.add_argument("--top", type=int, default=5,
                   help="How many top processes to list (default 5)")
    p.add_argument("--sort", choices=("cpu", "mem"), default="cpu",
                   help="Rank top processes by cpu or mem (default cpu)")
    p.add_argument("--compare", default="", metavar="OLD_JSON",
                   help="Compare a saved JSON snapshot against now")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.compare:
        try:
            old = json.loads(Path(args.compare).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print("cannot read compare file: %s" % e, file=sys.stderr)
            return 2
        out = "\n".join(compare(old))
        print(out)
        if args.save:
            Path(args.save).write_text(out + "\n", encoding="utf-8")
            print("saved", args.save)
        return 0
    sections = SECTIONS
    if args.only:
        wanted = [s.strip().lower() for s in args.only.split(",") if s.strip()]
        bad = [s for s in wanted if s not in SECTIONS]
        if bad:
            print("unknown section(s): %s (choose from %s)" % (
                ", ".join(bad), ",".join(SECTIONS)), file=sys.stderr)
            return 2
        sections = tuple(s for s in SECTIONS if s in wanted)
    snap = collect(sections, top_n=max(1, args.top), sort_by=args.sort)
    out = json.dumps(snap, indent=2) if args.json else render_text(snap)
    print(out)
    if args.save:
        Path(args.save).write_text(out + "\n", encoding="utf-8")
        print("saved", args.save)
    return 0


if __name__ == "__main__":
    sys.exit(main())
