"""Record host, child process tree and device load while running an offline benchmark."""
import argparse
import csv
from pathlib import Path
import subprocess
import sys
from threading import Thread
from time import perf_counter

import psutil


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("benchmark", choices=["screen_capacity", "training_search", "batch_search", "features", "exact_batch"])
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    fields = ["utilization.gpu", "utilization.memory", "memory.used", "memory.total",
              "power.draw", "clocks.sm", "temperature.gpu"]
    with args.output.open("x", newline="") as stream, subprocess.Popen(
        ["nvidia-smi", "-i", "0", "--query-gpu=" + ",".join(fields),
         "--format=csv,noheader,nounits", "-lms", "200"], stdout=subprocess.PIPE,
        text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ) as smi:
        writer = csv.writer(stream)
        writer.writerow(["time", "cpu_pct", "busy_core_pct", "process_cpu_pct", "rss_bytes",
                         "available_bytes", "total_bytes", "swap_bytes", *fields,
                         "private_bytes", "page_faults", "per_core_pct"])
        samples = 0
        with subprocess.Popen([sys.executable, "-u", "-m", "backend.utils.benchmark_" + args.benchmark,
                               *args.args]) as job:
            root = psutil.Process(job.pid)

            def log():
                nonlocal samples
                previous = {}
                psutil.cpu_percent(percpu=True)
                for line in smi.stdout:
                    if job.poll() is not None:
                        return
                    cores = psutil.cpu_percent(percpu=True)
                    memory = psutil.virtual_memory()
                    current = {}
                    rss = load = private = faults = 0
                    try:
                        for process in [root, *root.children(recursive=True)]:
                            process = previous.get(process.pid, process)
                            info = process.memory_info()
                            rss += info.rss
                            private += getattr(info, "private", 0)
                            faults += getattr(info, "num_page_faults", 0)
                            load += process.cpu_percent()
                            current[process.pid] = process
                    except psutil.NoSuchProcess:
                        continue
                    writer.writerow([perf_counter(), sum(cores)/len(cores), max(cores),
                        load if previous else "", rss, memory.available, memory.total,
                        psutil.swap_memory().used, *[v.strip() for v in line.split(",")],
                        private if hasattr(info, "private") else "",
                        faults if hasattr(info, "num_page_faults") else "",
                        "|".join(map(str, cores))])
                    samples += 1
                    stream.flush()
                    previous = current

            thread = Thread(target=log)
            thread.start()
            try:
                status = job.wait()
            finally:
                smi.terminate()
                thread.join()
            if status or not samples:
                raise SystemExit(status or "GPU monitor stopped unexpectedly")


if __name__ == "__main__":
    main()
