========================================
One-Shot System Snapshot (sys_snapshot.py)
========================================
Curated by: smallrug2
License: MIT (see LICENSE file)


WHAT IT DOES
------------
Prints/saves a one-shot snapshot of the machine as text or JSON:
system (OS, hostname, user, Python, boot time, uptime), CPU (model,
counts, total and per-core percent, load average), memory (RAM + swap),
disks per mount, top processes by CPU or memory, network interfaces
with IPv4 addresses, and NVIDIA GPU stats when nvidia-smi is present.

New in 2.0.0:
- New sections: system, network, GPU; RAM gained used/free and swap.
- --only SECTION,... picks which sections to collect.
- --top N and --sort cpu|mem control the process list.
- --compare OLD.json diffs a saved snapshot against now and calls
  out reboots, CPU/RAM/disk movement and new top processes.


REQUIREMENTS
------------
Python 3.8+ only - works with stdlib; better with psutil:
    pip install psutil


HOW TO RUN
----------
    python sys_snapshot.py --help
    python sys_snapshot.py
    python sys_snapshot.py --json --save snap.json
    python sys_snapshot.py --only cpu,memory,disks
    python sys_snapshot.py --compare snap.json


PLATFORM
--------
Windows + Linux + Mac: yes.


CREDITS
-------
If this script helped you, a star on the repo is appreciated.
