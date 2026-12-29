import contextlib
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile
from polyoffice import selfdev as sd
from tests.test_live_office import FixtureRuntime
from polyoffice.cli_runtime import CliRuntime, require_dispatch
from polyoffice.live_runtime import LiveBlocked
from polyoffice.live_pilot import SinglePilot
from tests.test_cli_runtime import ACCOUNT, MODEL, consent


def archive(items):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for p,data in items: z.writestr(p,data)
    return buf.getvalue()


BASE={'polyoffice/__init__.py':b'__version__="test"\n', 'polyoffice/fixture.py':b'VALUE=1\n',
      'polyoffice/reference.py':b'REF=2\n','tests/__init__.py':b'', 'README.md':b'# Base\n'}


def base_zip(files=BASE):return archive([('PolyOffice_test/'+p,data) for p,data in files.items()])


def make_changes(base=BASE,changes=None,*,ref=True,qa=True):
    changes={'polyoffice/fixture.py':b'VALUE=2\n','tests/test_new.py':b'assert True\n'} if changes is None else changes
    rows=[{'path':p,'original_sha256':sd.sha(base[p]) if p in base else None,'candidate_sha256':sd.sha(data),'changed':True} for p,data in changes.items()]
    if ref:rows.append({'path':'polyoffice/reference.py','original_sha256':sd.sha(base['polyoffice/reference.py']),'candidate_sha256':sd.sha(base['polyoffice/reference.py']),'changed':False})
    manifest={'format':'polyoffice-candidate-v1','published':False,'scope':'selected_files_only','qa':{'approved':qa,'state':'approved' if qa else 'rejected'},'files':rows}
    return manifest,[('candidate/'+p,data) for p,data in changes.items()]


def candidate(**kw):
    m,items=make_changes(**kw);return archive([('manifest.json',json.dumps(m)),*items])


class PreviewTests(unittest.TestCase):
    def setUp(self):self.b=base_zip();self.c=candidate();self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
    def test_full_preview_and_review_hash(self):
        report,files=sd.inspect(self.b,self.c);self.assertEqual(files['polyoffice/fixture.py'],b'VALUE=2\n');self.assertEqual(files['polyoffice/reference.py'],BASE['polyoffice/reference.py']);self.assertEqual(len(files),6);self.assertEqual(report['python_syntax_checked'],5);self.assertFalse(report['release_approved']);self.assertEqual(report['runtime_tests'],'not_run');self.assertEqual(report['qa_evidence'],'manifest_claim_only');self.assertEqual(report,sd.inspect(self.b,self.c)[0])
    def test_prepare_side_by_side_and_manifest(self):
        out=self.root/'preview.zip';r,_=sd.inspect(self.b,self.c);prepared=sd.prepare(self.b,self.c,r['review_sha256'],out);self.assertEqual(prepared['status'],'PREVIEW_ONLY');self.assertEqual(prepared['output_sha256'],sd.sha(out.read_bytes()));members=sd.members(out.read_bytes());root=next(iter(members)).split('/')[0];self.assertEqual(json.loads(members[root+'/'+sd.REVIEW]),r);self.assertEqual(members[root+'/polyoffice/fixture.py'],b'VALUE=2\n');self.assertEqual(sd.base_files(self.b),BASE)
    def test_no_overwrite(self):
        out=self.root/'preview.zip';out.write_bytes(b'original');r,_=sd.inspect(self.b,self.c)
        with self.assertRaises(FileExistsError):sd.prepare(self.b,self.c,r['review_sha256'],out)
        self.assertEqual(out.read_bytes(),b'original')
    def test_failed_final_link_leaves_no_preview(self):
        out=self.root/'preview.zip';r,_=sd.inspect(self.b,self.c)
        with patch('polyoffice.selfdev.os.'+('rename' if sd.os.name=='nt' else 'link'),side_effect=OSError('unsupported')),self.assertRaises(OSError):sd.prepare(self.b,self.c,r['review_sha256'],out)
        self.assertFalse(out.exists());self.assertEqual(list(self.root.iterdir()),[])
    def test_real_stage_export_compatible(self):
        from polyoffice.live_office import LiveOffice
        from polyoffice.live_runtime import Reply
        from polyoffice.workspace import Workspace
        from tests.test_live_office import consent as office_consent
        from tests.test_agent_tools import review_team,review_plan,write,finish,action,qa_review
        office=LiveOffice(self.root/'ledger.sqlite');self.addCleanup(office.close)
        ws=Workspace(self.root/'workspace',lambda p:p=='p');ws.create('p','polyoffice',directory=True)
        name='polyoffice/fixture.py';ref='polyoffice/reference.py'
        for path in (name,ref):ws.create('p',path).write_bytes(BASE[path])
        j=office.create('p','account','change fixture',review_team(),tool_files={p:BASE[p].decode() for p in (name,ref)},max_turns=18)
        r=FixtureRuntime();outputs=[review_plan(),write(name,'VALUE=3\n',sd.sha(BASE[name])),finish(),action('read',path=name),qa_review(),'final'];r.run.side_effect=[Reply(x,{},str(i)) for i,x in enumerate(outputs)]
        self.assertEqual(office.run(j,r,office_consent()),'completed')
        exported=office.stage.export_candidate(j,'p',ws)
        report,files=sd.inspect(self.b,exported);self.assertEqual(files[name],b'VALUE=3\n');self.assertEqual(ws.read('p',name)[0],BASE[name].decode());self.assertFalse(report['release_approved'])
    def test_changed_review_blocks(self):
        out=self.root/'preview.zip';r,_=sd.inspect(self.b,self.c);c=candidate(changes={'polyoffice/fixture.py':b'VALUE=9\n'})
        with self.assertRaises(ValueError):sd.prepare(self.b,c,r['review_sha256'],out)
        self.assertFalse(out.exists())
    def test_reference_changed(self):
        with self.assertRaisesRegex(ValueError,'referans'):sd.inspect(base_zip({**BASE,'polyoffice/reference.py':b'REF=9\n'}),self.c)
    def test_original_changed(self):
        with self.assertRaises(ValueError):sd.inspect(base_zip({**BASE,'polyoffice/fixture.py':b'VALUE=9\n'}),self.c)
    def test_new_target_already_exists(self):
        with self.assertRaises(ValueError):sd.inspect(base_zip({**BASE,'tests/test_new.py':b'assert True\n'}),self.c)
    def test_qa_rejection(self):
        with self.assertRaises(ValueError):sd.inspect(self.b,candidate(qa=False))
    def test_tamper_content(self):
        m,items=make_changes();items[0]=(items[0][0],b'VALUE=3\n')
        with self.assertRaises(ValueError):sd.inspect(self.b,archive([('manifest.json',json.dumps(m)),*items]))
    def test_extra_content_rejected(self):
        m,items=make_changes()
        with self.assertRaises(ValueError):sd.inspect(self.b,archive([('manifest.json',json.dumps(m)),*items,('candidate/extra.py',b'pass')]))
    def test_invalid_python(self):
        with self.assertRaisesRegex(ValueError,'sözdizimi'):sd.inspect(self.b,candidate(changes={'polyoffice/fixture.py':b'def bad(:\n'}))
    def test_candidate_code_not_executed(self):
        marker=self.root/'marker';code=f'from pathlib import Path\nPath({str(marker)!r}).write_text("bad")\n'.encode();c=candidate(changes={'polyoffice/fixture.py':code});r,_=sd.inspect(self.b,c);sd.prepare(self.b,c,r['review_sha256'],self.root/'preview.zip');self.assertFalse(marker.exists())
    def test_invalid_json(self):
        with self.assertRaises(ValueError):sd.inspect(self.b,candidate(changes={'docs/new.json':b'{"x": NaN}'}))
    def test_no_database_or_launcher_changes(self):
        for p in ('polyoffice/auth.json','polyoffice/data.sqlite','BASLAT.bat','requirements.txt'):
            with self.subTest(p=p),self.assertRaises(ValueError):sd.inspect(self.b,candidate(changes={p:b'bad'}))
    def test_paths_and_case_collisions(self):
        for p in ('../escape.py','/absolute.py','C:/a.py','polyoffice/REFERENCE.py','polyoffice/fixture.py/x.py','POLYOFFICE/new.py'):
            with self.subTest(p=p),self.assertRaises(ValueError):sd.inspect(self.b,candidate(changes={p:b'pass'}))
    def test_duplicate_and_symlink_zip(self):
        for p in ('a.py','A.py'):
            with self.subTest(p=p),self.assertRaises(ValueError):sd.members(archive([('a.py',b'1'),(p,b'2')]))
        link=zipfile.ZipInfo('polyoffice/link.py');link.create_system=3;link.external_attr=(stat.S_IFLNK|0o777)<<16
        with self.assertRaises(ValueError):sd.members(archive([(link,b'outside')]))
    def test_bounds_and_file_folder_conflict(self):
        with self.assertRaises(ValueError):sd.members(archive([('huge.py',b'x'*(sd.MAX_MEMBER+1))]))
        with self.assertRaises(ValueError):sd.members(archive([('a',b'x'),('a/b',b'y')]))
    def test_cli_inspect_then_prepare(self):
        b=self.root/'base.zip';c=self.root/'candidate.zip';o=self.root/'out.zip';b.write_bytes(self.b);c.write_bytes(self.c)
        args=['--base',str(b),'--candidate',str(c)]
        with contextlib.redirect_stdout(io.StringIO()) as log:self.assertEqual(sd.main(['inspect',*args]),0)
        r=json.loads(log.getvalue());self.assertFalse(o.exists())
        with contextlib.redirect_stdout(io.StringIO()):self.assertEqual(sd.main(['prepare',*args,'--review-sha256',r['review_sha256'],'--output',str(o)]),0)
        self.assertTrue(o.is_file());self.assertEqual(b.read_bytes(),self.b);self.assertEqual(c.read_bytes(),self.c)


class AdmissionTests(unittest.TestCase):
    def test_real_cli_blocks_before_metadata_or_transport(self):
        meta=Mock();r=CliRuntime('/fake',metadata_fn=meta);c=consent(1)
        with patch('polyoffice.cli_runtime.subprocess.run') as process,self.assertRaises(LiveBlocked):r.run(ACCOUNT,c,MODEL,'low','','task')
        process.assert_not_called();meta.assert_not_called();self.assertEqual(c.calls,1)
    def test_default_guard_no_toggle(self):
        with patch.dict('os.environ',{'POLYOFFICE_ALLOW_LIVE':'1'}),self.assertRaises(LiveBlocked):require_dispatch()
    def test_rest_pilot_real_block_before_credentials(self):
        creds=Mock();p=SinglePilot(None,'a',{'client':'c'},['m'],credential_fn=creds)
        with self.assertRaises(LiveBlocked):p.run('m',None,explicit=True)
        self.assertFalse(p.used);creds.assert_not_called()
    def test_team_launcher_no_process(self):
        from polyoffice.cli_team_pilot import main
        with patch('sys.argv',['pilot']),patch('polyoffice.cli_team_pilot.executable') as exe,contextlib.redirect_stdout(io.StringIO()):self.assertEqual(main(),1)
        exe.assert_not_called()
    def test_rest_launcher_no_process(self):
        from polyoffice.live_pilot import main
        with patch('sys.argv',['pilot']),patch('polyoffice.live_pilot.Vault') as vault,contextlib.redirect_stdout(io.StringIO()):self.assertEqual(main(),1)
        vault.assert_not_called()
    def test_ui_guard_before_account_or_consent(self):
        from polyoffice.live_panel import LivePanel
        panel=object.__new__(LivePanel)
        with patch('polyoffice.live_panel.messagebox.askyesno') as ask,self.assertRaises(LiveBlocked):panel.consent()
        ask.assert_not_called()

if __name__=='__main__':unittest.main()
