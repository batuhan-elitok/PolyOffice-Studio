"""Synthetic Windows/SQLite benchmark. Run from the project root with python -B -m docs.maintenance_benchmark."""
from contextlib import closing
from pathlib import Path
import sqlite3
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from polyoffice.demo import DemoOffice
from polyoffice.live_office import LiveOffice
from polyoffice.migrations import upgrade_copy

QUERIES = {
    'demo.sqlite': (
        ('chat history', "SELECT prompt,answer FROM chat_turn WHERE session=? AND state='completed' ORDER BY rowid", ('s7',)),
        ('sessions by project', 'SELECT id FROM chat_session WHERE project=?', ('p7',)),
        ('skill assignment', 'SELECT 1 FROM demo_assignment WHERE skill=? LIMIT 1', ('k7',)),
    ),
    'live-office.sqlite': (
        ('active project jobs', "SELECT agents FROM live_job WHERE project=? AND state IN ('ready','running','paused','uncertain')", ('p7',)),
        ('account and state', "SELECT id FROM live_job WHERE account=? AND state='ready'", ('a7',)),
        ('job history event', "SELECT 1 FROM live_event WHERE job=? AND kind='quota_provider_resume' LIMIT 1", ('j7',)),
        ('project UI ordering', 'SELECT * FROM live_job WHERE project=? ORDER BY rowid DESC', ('p7',)),
    ),
}


def seed(root, count):
    with closing(DemoOffice(root / 'demo.sqlite')), closing(LiveOffice(root / 'live-office.sqlite')):
        pass
    with closing(sqlite3.connect(root / 'demo.sqlite')) as db, db:
        db.executemany('INSERT INTO demo_project VALUES (?,0)', ((f'p{i}',) for i in range(50)))
        db.executemany('INSERT INTO agent_profile VALUES (?,?,?)',
                       ((f'u{i}', f'p{i%50}', f'Agent {i}') for i in range(count)))
        db.executemany("INSERT INTO chat_session VALUES (?,'mock','fixture',?,'dev',?,'test','low',NULL,NULL)",
                       ((f's{i}', f'p{i%50}', f'u{i}') for i in range(count)))
        db.executemany("INSERT INTO chat_turn(id,session,task,prompt,state,answer) VALUES (?,?,'test','prompt','completed','ok')",
                       ((f't{i}', f's{i%(count//5)}') for i in range(count)))
        db.executemany("INSERT INTO demo_employee(id,session,role) VALUES (?,?,'dev')",
                       ((f'u{i}', f's{i}') for i in range(count)))
        db.executemany("INSERT INTO demo_skill VALUES (?,'skill','fixture','text',?,'approved',NULL)",
                       ((f'k{i}', f'digest{i}') for i in range(50)))
        db.executemany('INSERT INTO demo_assignment VALUES (?,?)', ((f'u{i}', f'k{i%50}') for i in range(count)))
    with closing(sqlite3.connect(root / 'live-office.sqlite')) as db, db:
        db.executemany("INSERT INTO live_job VALUES (?,?,?,'test','[]',0,'ref',?,0,'')",
                       ((f'j{i}', f'p{i%50}', f'a{i%50}', 'ready' if i%3 else 'done') for i in range(count)))
        db.executemany("INSERT INTO live_event VALUES (NULL,?,0,?,'{}')",
                       ((f'j{i%count}', 'quota_provider_resume' if i == count+7 else 'fixture') for i in range(count*3)))


def read(path, queries):
    with closing(sqlite3.connect(path)) as db:
        result = {}
        for label, query, args in queries:
            expected = db.execute(query, args).fetchall()
            plan = ' | '.join(r[3] for r in db.execute('EXPLAIN QUERY PLAN ' + query, args))
            samples = []
            for _ in range(7):
                start = perf_counter_ns()
                for _ in range(120):
                    db.execute(query, args).fetchall()
                samples.append((perf_counter_ns() - start) / 120 / 1000)
            result[label] = expected, median(samples), plan
        return result


def main():
    print(f'Python SQLite {sqlite3.sqlite_version}; warm medians (7 x 120 calls), us/query')
    for count in (100, 500, 5000):
        with TemporaryDirectory(prefix='polyoffice-bench-') as tmp:
            root = Path(tmp)
            seed(root, count)
            for name, queries in QUERIES.items():
                path = root / name
                before_size = path.stat().st_size
                before = read(path, queries)
                start = perf_counter_ns()
                upgrade_copy(path, name)
                elapsed = (perf_counter_ns() - start) / 1e6
                after = read(path, queries)
                print(f'{count} {name}: {before_size} -> {path.stat().st_size} bytes, upgrade {elapsed:.2f} ms')
                for label, (rows, old_us, old_plan) in before.items():
                    new_rows, new_us, new_plan = after[label]
                    assert rows == new_rows, label
                    print(f'  {label}: {old_us:.2f} -> {new_us:.2f} us; {len(rows)} rows')
                    print(f'    {old_plan} -> {new_plan}')


if __name__ == '__main__':
    main()
