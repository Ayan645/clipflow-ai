"""Measure complete graphics CLI render times and sampled process-tree RSS on macOS."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time


def rss_tree(root):
    rows = [tuple(map(int, row.split())) for row in
            subprocess.check_output(["ps", "-axo", "pid=,ppid=,rss="]).splitlines() if row.strip()]
    ids = {root}
    while True:
        children = {pid for pid, parent, _ in rows if parent in ids}
        if children <= ids:
            return sum(rss for pid, _, rss in rows if pid in ids) / 1024
        ids |= children


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("timeline", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    script = Path(__file__).with_name("render_graphics.py")
    for engine in ("editorial", "browser"):
        output = args.output_dir / (engine + ".mp4")
        cmd = [sys.executable, str(script), str(args.plate), str(args.timeline), str(output), "--engine", engine]
        start = time.monotonic()
        peak = 0.
        with subprocess.Popen(cmd) as proc:
            while proc.poll() is None:
                peak = max(peak, rss_tree(proc.pid))
                time.sleep(.08)
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, cmd)
        print(json.dumps(dict(engine=engine, wall_sec=round(time.monotonic()-start, 3),
                              sampled_process_tree_rss_mib=round(peak,1))),flush=True)


if __name__ == "__main__":
    main()
