import sys,json,sqlite3
from pathlib import Path
from unittest.mock import Mock
from polyoffice import __version__
from polyoffice.live_office import LiveOffice
from polyoffice.live_runtime import Reply,LiveQuota
from polyoffice.demo import DemoOffice
from tests.test_live_office import agent,consent
from polyoffice.workspace import Workspace
root=Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=True)
o=LiveOffice(root/'live-office.sqlite')
a=agent('fixture-agent');done=o.create('p','account','old completed goal',[a]);r=Mock();r.run.return_value=Reply('old response',{'total_tokens':17,'input_tokens':12,'output_tokens':5},'old-response');assert o.run(done,r,consent())=='completed'
paused=o.create('p','account','old quota goal',[a]);r.run.side_effect=LiveQuota('quota');assert o.run(paused,r,consent())=='paused'
ready=o.create('p','other-account','old ready goal',[a]);o.close()
d=DemoOffice(root/'demo.sqlite');d.create_project('p');d.seed_base('p');agents=[x['id'] for x in d.agents('p')];d.close()
manifest={'source_version':__version__,'done':done,'paused':paused,'ready':ready,'agents':agents}
(root/'manifest.json').write_text(json.dumps(manifest));print('OLD',__version__, 'completed/paused/ready=3; local agents=',len(agents))
