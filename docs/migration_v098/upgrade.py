import sys,json,sqlite3,shutil
from pathlib import Path
from unittest.mock import Mock
from polyoffice import __version__
from polyoffice.live_office import LiveOffice
from polyoffice.live_runtime import Reply
from polyoffice.demo import DemoOffice
from tests.test_live_office import consent
for version in ('v090','v095'):
    source=Path(sys.argv[1])/version;root=source.with_name(version+'_upgraded');shutil.copytree(source,root,dirs_exist_ok=True)
    m=json.loads((root/'manifest.json').read_text());o=LiveOffice(root/'live-office.sqlite');d=DemoOffice(root/'demo.sqlite')
    assert o.db.execute('PRAGMA integrity_check').fetchone()[0]=='ok';assert d.db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    assert not o.db.execute('PRAGMA foreign_key_check').fetchall();assert not d.db.execute('PRAGMA foreign_key_check').fetchall()
    assert sorted(x['id'] for x in d.agents('p'))==sorted(m['agents']);assert o.get(m['done'])['state']=='completed';assert o.steps(m['done'])[0]['answer']=='old response';assert o.usage('p')[('agent','fixture-agent')]['reported']==17
    assert o.get(m['paused'])['state']=='paused' and o.pool_paused('account');assert o.get(m['ready'])['state']=='ready'
    o.resume(m['paused'],quota_checked=True);r=Mock();r.run.return_value=Reply('resumed with fixture',{'total_tokens':5},'new-response');assert o.run(m['paused'],r,consent())=='completed';assert r.run.call_count==1;assert o.get(m['ready'])['state']=='ready'
    assert o.db.execute('PRAGMA integrity_check').fetchone()[0]=='ok';assert not o.db.execute('PRAGMA foreign_key_check').fetchall();o.close();d.close()
    # Restore old DB from untouched source; never downgrade by opening new schema in old version.
    rollback=source.with_name(version+'_rollback');shutil.copytree(source,rollback,dirs_exist_ok=True)
    with sqlite3.connect(rollback/'live-office.sqlite') as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok';assert db.execute('SELECT state FROM live_job WHERE id=?',(m['paused'],)).fetchone()[0]=='paused'
    print(f"PASS {m['source_version']} -> {__version__}: old generated databases, 3 jobs, 3 agent IDs, history, usage, paused pool, mock resume once, intact backup/rollback")
