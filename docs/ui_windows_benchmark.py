"""Windows-only offline benchmark. Arguments refer to extracted source trees."""
import argparse
from collections import Counter
from contextlib import closing
import ctypes as ct
from ctypes import wintypes as wt
import hashlib
import inspect
import json
from pathlib import Path
import platform
import sqlite3
from statistics import median
import sys
import tempfile
from time import perf_counter, process_time


class Memory(ct.Structure):
    _fields_ = [('cb', wt.DWORD), ('page_faults', wt.DWORD)] + [
        (field, ct.c_size_t) for field in ('peak_ws', 'ws', 'peak_paged', 'paged',
                                            'peak_nonpaged', 'nonpaged', 'pagefile',
                                            'peak_pagefile', 'private')
    ]


def memory():
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    kernel.GetCurrentProcess.restype = wt.HANDLE
    psapi = ct.WinDLL('psapi', use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = (wt.HANDLE, ct.POINTER(Memory), wt.DWORD)
    psapi.GetProcessMemoryInfo.restype = wt.BOOL
    values = Memory()
    values.cb = ct.sizeof(values)
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ct.byref(values), values.cb):
        raise ct.WinError(ct.get_last_error())
    return values.ws, values.private, values.peak_ws


def measure(fn, databases, repetitions=7, setup=lambda: None):
    counts = Counter()
    def tracer(sql):
        keyword = sql.lstrip().split(maxsplit=1)[0].upper()
        if keyword in ('SELECT', 'PRAGMA'):
            counts[keyword] += 1
    setup()
    traced_start = perf_counter()
    for db in databases:
        db.set_trace_callback(tracer)
    try:
        observed = fn()
    finally:
        for db in databases:
            db.set_trace_callback(None)
    batch = max(1, min(120, round(0.080/max(0.0001, perf_counter()-traced_start))))
    digest = hashlib.sha256(repr(observed).encode()).hexdigest() if observed is not None else None
    del observed
    walls, cpus, rss_delta, private_delta, peaks = [], [], [], [], []
    for _ in range(repetitions):
        before = memory()
        total_wall = total_cpu = 0
        for _ in range(batch):
            setup()
            wall, cpu = perf_counter(), process_time()
            result = fn()
            total_wall += perf_counter()-wall
            total_cpu += process_time()-cpu
            del result
        walls.append(total_wall*1000/batch)
        cpus.append(total_cpu*1000/batch)
        current = memory()
        rss_delta.append(current[0]-before[0])
        private_delta.append(current[1]-before[1])
        peaks.append(current[2])
    return {'selects': counts['SELECT'], 'pragmas': counts['PRAGMA'], 'repeats_per_sample': batch,
            'wall_ms': round(median(walls), 3), 'cpu_ms': round(median(cpus), 3),
            'working_set_delta_kib': round(median(rss_delta)/1024, 1),
            'private_delta_kib': round(median(private_delta)/1024, 1),
            'process_peak_working_set_kib': round(max(peaks)/1024, 1), 'result_sha256': digest}


def seed(root, count):
    from polyoffice.demo import DemoOffice
    from polyoffice.live_office import LiveOffice
    with closing(DemoOffice(root/'demo.sqlite')) as demo:
        demo.create_project('p')
        demo.seed_base('p')
    with closing(LiveOffice(root/'live-office.sqlite')) as live, live.tx():
        jobs, steps = [], []
        for i in range(count):
            job = f'job-{i:05d}'
            identity = f'fixture-{i%14}'
            agents = json.dumps([{'id': identity, 'name': identity, 'role': 'Developer',
                                  'department': 'fixture', 'model': 'default', 'effort': 'default', 'skills': []}])
            state = ('completed', 'failed', 'uncertain', 'ready')[i%4]
            usage = json.dumps({'input_tokens': 20, 'cached_tokens': i%24,
                                'output_tokens': 5, 'total_tokens': 25} if i%3 else {})
            jobs.append((job,'p','cli:fixture',f'fixture task {i}',agents,2,'',state,i,'fixture status'))
            steps.append((job,0,identity,'single','fixture',state,'{}','fixture reply'*16,usage,f'response-{i}'))
        live.db.executemany('INSERT INTO live_job VALUES(?,?,?,?,?,?,?,?,?,?)',jobs)
        live.db.executemany('INSERT INTO live_step VALUES(?,?,?,?,?,?,?,?,?,?)',steps)


def run(root, count):
    import tkinter as tk
    from polyoffice.demo import DemoOffice
    from polyoffice.desktop import Desktop
    from polyoffice.live_bridge import agent_states, usage_rows, view_jobs
    from polyoffice.live_office import LiveOffice
    seed(root, count)
    with closing(LiveOffice(root/'live-office.sqlite')) as live:
        history = (lambda: view_jobs(live,'p',limit=100)) if 'limit' in inspect.signature(view_jobs).parameters else lambda: view_jobs(live,'p')[:100]
        result = {
            'usage': measure(lambda: live.usage('p'), [live.db]),
            'usage_rows': measure(lambda: usage_rows(live,['p'],'agent'), [live.db]),
            'history_100': measure(history, [live.db]),
            'agent_states': measure(lambda: agent_states(live,'p'), [live.db]),
        }
    root_ui = tk.Tk()
    app = Desktop(root_ui, DemoOffice(root/'demo.sqlite'), custom_chrome=False)
    try:
        root_ui.update_idletasks()
        root_ui.after_cancel(app.after)
        databases = [app.office.db, app.live_panel.ledger.db]
        def timer():
            app.timer()
            root_ui.after_cancel(app.after)
        result['hidden_idle_10_ticks'] = measure(lambda: [timer() for _ in range(10)], databases)
        # A separate writer models a worker commit with normal application UI hidden.
        with closing(sqlite3.connect(root/'live-office.sqlite', isolation_level=None)) as writer:
            counter = 0
            def external():
                nonlocal counter
                counter += 1
                writer.execute('UPDATE live_job SET detail=? WHERE id=?', (f'tick {counter}', 'job-00000'))
            result['hidden_after_commit'] = measure(timer, databases, setup=external)
        result['loaded_process_memory_kib'] = [round(n/1024, 1) for n in memory()]
        return result
    finally:
        app.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--tree', type=Path, required=True)
    parser.add_argument('--jobs', type=int, choices=(100,500,5000), required=True)
    args=parser.parse_args()
    sys.path.insert(0,str(args.tree.resolve()))
    with tempfile.TemporaryDirectory(prefix='polyoffice-ui-bench-') as directory:
        response = {'machine': platform.platform(), 'python': platform.python_version(),
                    'sqlite': sqlite3.sqlite_version, 'jobs': args.jobs,
                    'metrics': run(Path(directory), args.jobs)}
    print(json.dumps(response, ensure_ascii=False))

