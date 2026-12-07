"""Opt-in actual Tk smoke tests; use xvfb-run on headless Linux."""
import os
import tempfile
import unittest
from pathlib import Path

@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in: desktop display required')
class DesktopTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from polyoffice.desktop import Desktop
        from polyoffice.demo import DemoOffice
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=tk.Tk(); self.app=Desktop(self.root,DemoOffice(Path(self.tmp.name)/'test.sqlite')); self.root.update(); self.addCleanup(self.app.close)

    def test_launch_and_task_history(self):
        from unittest.mock import patch
        a=self.app; self.assertEqual(len(a.people.get_children()),3)
        a.prompt.insert('1.0','offline UI test')
        with patch.object(a,'confirm_team',return_value=True):a.submit()
        while a.office.tick():pass
        a.refresh()
        task=a.task_tree.get_children()[0]; a.task_tree.selection_set(task); a.task_details(); self.assertIn('SİMÜLASYON',a.task_info.get('1.0','end')); self.assertIn('offline UI test',a.task_info.get('1.0','end'))

    def test_observer_preview_not_dispatch_and_scope_switch(self):
        a=self.app; a.question.insert('1.0','test prompt'); a.draft(); a.transfer_draft(); self.assertIn('test prompt',a.prompt.get('1.0','end')); self.assertEqual(a.office.tasks(a.project.get()),[])
        a.project.set(a.office.create_project('another')); a.refresh(); self.assertEqual(a.prompt.get('1.0','end-1c'),''); self.assertEqual(a.draft_box.get('1.0','end-1c'),'')

    def test_skill_import_and_preview(self):
        a=self.app; a.import_samples(); a.refresh(); ids=a.skill_tree.get_children(); self.assertEqual(len(ids),15); a.skill_tree.selection_set(ids[0]); a.skill_details(); self.assertIn('SHA-256',a.skill_info.get('1.0','end'))
        a.office.inspect_skill(ids[0]); a.refresh(); self.assertIn('static-only',a.skill_info.get('1.0','end'))

    def test_all_tabs_visible_and_timer(self):
        a=self.app
        for tab in a.tabs.tabs():a.tabs.select(tab); self.root.update_idletasks()
        self.assertGreater(a.tabs.winfo_width(),300);self.assertEqual(a.tabs.winfo_width(),a.center.winfo_width())
        a.office.simulate_quota(20); a.refresh(); self.assertIn('Kota testi:',a.status.get())

    def test_four_columns_and_resize_visibility(self):
        a=self.app
        for width,height in [(1500,900),(1280,720),(1050,620)]:
            self.root.geometry(f'{width}x{height}+0+0');self.root.update()
            panels=(a.nav,a.explorer,a.center,a.right)
            self.assertTrue(all(p.winfo_ismapped() for p in panels))
            self.assertTrue(all(p.winfo_width()>100 for p in panels))
            for left,right in zip(panels,panels[1:]):self.assertLessEqual(left.winfo_x()+left.winfo_width(),right.winfo_x())
            self.assertLessEqual(a.right.winfo_x()+a.right.winfo_width(),a.body.winfo_width())
            self.assertGreater(a.prompt.winfo_height(),35);self.assertGreater(a.question.winfo_height(),35)
        a.toggle_observer();self.root.update();self.assertFalse(a.right.winfo_ismapped());a.toggle_observer();self.root.update();self.assertTrue(a.right.winfo_ismapped())
        a.toggle_explorer();self.root.update();self.assertFalse(a.explorer.winfo_ismapped());a.toggle_explorer();self.root.update();self.assertTrue(a.explorer.winfo_ismapped())

    def test_blueprint_cards_and_right_click(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        a=self.app;a.office.seed_team(a.project.get());a.refresh();a.open_page('office');self.root.update();a.redraw_graph(True)
        self.assertEqual(len(a.graph_rects),7)
        agents={x['id']:x for x in a.office.agents(a.project.get())};boxes={agents[aid]['role']:box for aid,box in a.graph_rects}
        self.assertLess(boxes['Prompt Architect'][3],boxes['Manager'][1]);self.assertLess(boxes['Manager'][3],boxes['Developer'][1])
        for i,(_,box) in enumerate(a.graph_rects):
            for _,other in a.graph_rects[i+1:]:self.assertTrue(box[2]<=other[0] or other[2]<=box[0] or box[3]<=other[1] or other[3]<=box[1])
        aid,box=a.graph_rects[0];event=SimpleNamespace(x=(box[0]+box[2])/2,y=(box[1]+box[3])/2)
        self.assertEqual(a.graph_agent(event),aid)
        with patch.object(a,'popup') as menu:a.graph_menu(event);self.assertIn('Çalışan özellikleri',[entry[0] for entry in menu.call_args[0][0]])
        with patch.object(a,'form',return_value={'model':'mock-local','effort':'high','lock':'Açık'}):a.edit_agent(aid)
        self.assertEqual(a.office.agent(a.project.get(),aid)['effort'],'high')

    def test_explorer_editor_save_close_and_isolation(self):
        from unittest.mock import patch
        a=self.app;p=a.project.get();a.workspace.create(p,'docs',True);a.workspace.create(p,'docs/a.md');a.refresh_files(True)
        self.assertTrue(a.files.exists('docs/a.md'));a.open_file('docs/a.md');self.root.update();key=(p,'docs/a.md');info=a.file_tabs[key]
        info['editor'].insert('1.0','# New\nhello');self.root.update();self.assertTrue(info['dirty']);a.save_current();self.assertEqual(a.workspace.read(p,'docs/a.md')[0],'# New\nhello');self.assertFalse(info['dirty'])
        info['editor'].insert('end',' more');self.root.update();self.assertTrue(info['dirty'])
        with patch('polyoffice.desktop.messagebox.askyesnocancel',return_value=None):self.assertFalse(a.close_editor(key))
        self.assertIn(key,a.file_tabs)
        a.office.create_project('second');a.refresh();a.project_list.selection_clear(0,'end');a.project_list.selection_set(a.project_names.index('second'))
        with patch('polyoffice.desktop.messagebox.askyesnocancel',return_value=None):a.switch_project();self.assertEqual(a.project.get(),p)
        a.project_list.selection_clear(0,'end');a.project_list.selection_set(a.project_names.index('second'))
        with patch('polyoffice.desktop.messagebox.askyesnocancel',return_value=True):a.switch_project()
        self.assertEqual(a.project.get(),'second');self.assertEqual(a.files.get_children(),());self.assertEqual(a.file_tabs,{})
        self.assertEqual(a.workspace.read(p,'docs/a.md')[0],'# New\nhello more')

    def test_crlf_roundtrip_editor(self):
        a=self.app;p=a.project.get();f=a.workspace.create(p,'a.v');f.write_bytes(b'module a;\r\nendmodule\r\n');a.open_file('a.v');self.root.update();key=(p,'a.v');e=a.file_tabs[key]['editor'];self.assertNotIn('\r',e.get('1.0','end-1c'));e.insert('1.0','// hi\n');a.save_editor(key);self.assertEqual(f.read_bytes(),b'// hi\r\nmodule a;\r\nendmodule\r\n')

    def test_observer_history_persist_and_no_task(self):
        a=self.app;p=a.project.get();a.question.insert('1.0','soru 123');a.ask();self.assertIn('soru 123',a.obs.get('1.0','end'));self.assertEqual(a.office.tasks(p),[]);a.draft();self.assertIn('soru 123',a.draft_box.get('1.0','end'));a.transfer_draft();self.assertEqual(a.office.tasks(p),[])
        a.project.set(a.office.create_project('other'));a.refresh();self.assertNotIn('soru 123',a.obs.get('1.0','end'));a.project.set(p);a.refresh();self.assertIn('soru 123',a.obs.get('1.0','end'))

    def test_custom_chrome_and_maximize_restore(self):
        a=self.app;self.assertTrue(self.root.overrideredirect());old=self.root.geometry();a.toggle_maximize();self.root.update();self.assertTrue(a.maximized);a.toggle_maximize();self.root.update();self.assertEqual(self.root.geometry(),old)

    def test_archive_list_is_alternate_view(self):
        a=self.app;a.open_page('office');self.root.update();a.toggle_agent_list();self.root.update();self.assertFalse(a.graph.winfo_ismapped());self.assertTrue(a.people.winfo_ismapped());a.toggle_agent_list();self.root.update();self.assertTrue(a.graph.winfo_ismapped());self.assertFalse(a.people.winfo_ismapped())

    def test_menu_tabs_stay_open_fixed_height_and_close(self):
        a=self.app;root=self.root
        for key in ('tasks','skills','resources','history','settings'):a.open_page(key);root.update()
        self.assertEqual(len(a.tabs.tabs()),7)
        for i in range(12):
            name=f'document-{i:02d}-long-file-name.txt';a.workspace.create(a.project.get(),name);a.open_file(name)
        root.update()
        for width,height in [(1500,900),(1280,720),(1050,620)]:
            root.geometry(f'{width}x{height}+0+0');root.update();a.open_page('settings');root.update()
            self.assertEqual(a.tabs.strip.winfo_height(),a.tabs.height)
            self.assertEqual(a.pages['settings'].winfo_y(),a.tabs.height+1)
            k,l,r,_=next(region for region in a.tabs._regions if region[0]==a.tabs.select());left=a.tabs.canvas.canvasx(0)
            self.assertGreaterEqual(l,left-1);self.assertLessEqual(r,left+a.tabs.canvas.winfo_width()+1)
        a.close_current_tab();self.assertNotIn(str(a.pages['settings']),a.tabs.tabs());a.open_page('settings');self.assertIn(str(a.pages['settings']),a.tabs.tabs())
        self.assertEqual(len(a.tabs.tabs()),19)
    def test_tab_click_and_close_dirty_editor_guard(self):
        from unittest.mock import patch
        a=self.app;root=self.root;a.open_page('skills');root.update();key=str(a.pages['skills']);_,left,right,_=next(r for r in a.tabs._regions if r[0]==key)
        a.tabs.canvas.event_generate('<Button-1>',x=int(right-a.tabs.canvas.canvasx(0)-a.px(13)),y=15);root.update();self.assertNotIn(key,a.tabs.tabs())
        p=a.project.get();a.workspace.create(p,'file.txt');a.open_file('file.txt');root.update();editor=a.file_tabs[(p,'file.txt')]['editor'];editor.insert('1.0','keep me');root.update();tab=a.tabs.select()
        _,l,r,_=next(x for x in a.tabs._regions if x[0]==tab)
        with patch('polyoffice.desktop.messagebox.askyesnocancel',return_value=None):a.tabs.canvas.event_generate('<Button-1>',x=int(r-a.tabs.canvas.canvasx(0)-a.px(13)),y=15);root.update()
        self.assertIn(tab,a.tabs.tabs());self.assertIn('keep me',editor.get('1.0','end'))
    def _drag(self,source,start,end):
        # Trigger Tk's real bindings, including implicit mouse button state.
        sx,sy=start;ex,ey=end;ox,oy=source.winfo_rootx(),source.winfo_rooty()
        source.event_generate('<ButtonPress-1>',x=int(sx-ox),y=int(sy-oy),rootx=int(sx),rooty=int(sy));self.root.update()
        source.event_generate('<B1-Motion>',x=int(ex-ox),y=int(ey-oy),rootx=int(ex),rooty=int(ey),state=256);self.root.update()
        source.event_generate('<ButtonRelease-1>',x=int(ex-ox),y=int(ey-oy),rootx=int(ex),rooty=int(ey));self.root.update()
    def test_palette_drag_drop_and_archive(self):
        a=self.app;p=a.project.get();a.open_page('office');self.root.update();g=a.graph;item=a.palette_roles['Researcher']
        before=len(a.office.agents(p));start=(item.winfo_rootx()+20,item.winfo_rooty()+8);end=(g.winfo_rootx()+g.winfo_width()/2,g.winfo_rooty()+35)
        self._drag(item,start,end);self.assertEqual(len(a.office.agents(p)),before+1)
        aid=next(x['id'] for x in a.office.agents(p) if x['role']=='Researcher');_,box=next(x for x in a.graph_rects if x[0]==aid)
        # Scroll the node into view if necessary, then drag it outside the graph.
        g.yview_moveto(max(0,(box[1]-20)/float(g.cget('scrollregion').split()[-1])));self.root.update();pos=(g.winfo_rootx()+(box[0]+box[2])/2,g.winfo_rooty()+(box[1]+box[3])/2-g.canvasy(0))
        self._drag(g,pos,(item.winfo_rootx()+20,item.winfo_rooty()+8));self.assertEqual(len(a.office.agents(p)),before);self.assertEqual(a.office.agents(p,True)[0]['id'],aid)
        a.office.archive(p,aid,restore=True);a.refresh();self.assertEqual(len(a.office.agents(p)),before+1)
    def test_drag_cancel_and_invalid_target(self):
        a=self.app;p=a.project.get();a.open_page('office');self.root.update();item=a.palette_roles['Developer'];x,y=item.winfo_rootx()+10,item.winfo_rooty()+10
        self._drag(item,(x,y),(a.nav.winfo_rootx()+15,a.nav.winfo_rooty()+40));self.assertEqual(len(a.office.agents(p)),3)
        item.event_generate('<ButtonPress-1>',x=10,y=10,rootx=x,rooty=y);item.event_generate('<B1-Motion>',x=60,y=60,rootx=x+50,rooty=y+50,state=256);self.root.update();a.cancel_agent_drag();item.event_generate('<ButtonRelease-1>',x=60,y=60,rootx=x+50,rooty=y+50);self.root.update();self.assertEqual(len(a.office.agents(p)),3);self.assertIsNone(a.drag_agent)
    def test_manager_plan_approval_and_real_records(self):
        from unittest.mock import patch
        a=self.app;p=a.project.get();a.prompt.insert('1.0','Verilog UART modülü yaz, test et')
        with patch.object(a,'confirm_team',return_value=False):a.submit()
        self.assertEqual(a.office.tasks(p),[]);self.assertEqual(len(a.office.agents(p)),3);self.assertIn('Verilog',a.prompt.get('1.0','end'))
        with patch.object(a,'confirm_team',return_value=True):a.submit()
        a.refresh();self.root.update();self.assertEqual(len(a.office.agents(p)),5);self.assertEqual(len(a.graph_rects),5);self.assertEqual(a.tabs.select(),str(a.pages['office']))
        while a.office.tick():pass
        a.refresh();self.assertTrue(all(t['state']=='completed' for t in a.office.tasks(p)))

    def test_busy_drag_archive_is_rejected(self):
        from unittest.mock import patch
        a=self.app;p=a.project.get();a.open_page('office');self.root.update();g=a.graph
        aid=a.office.add_role(p,'Developer');a.office.stop(True);a.office.queue(p,aid,'busy');a.refresh();self.root.update()
        _,box=next(x for x in a.graph_rects if x[0]==aid);g.yview_moveto(max(0,(box[1]-20)/float(g.cget('scrollregion').split()[-1])));self.root.update()
        pos=(g.winfo_rootx()+(box[0]+box[2])/2,g.winfo_rooty()+(box[1]+box[3])/2-g.canvasy(0))
        with patch('polyoffice.desktop.messagebox.showwarning') as warning:self._drag(g,pos,(a.palette.winfo_rootx()+10,a.palette.winfo_rooty()+20));self.assertTrue(warning.called)
        self.assertEqual(a.office.agent(p,aid)['role'],'Developer');self.assertEqual(a.office.agents(p,True),[])
    def test_actual_plan_dialog_can_cancel(self):
        a=self.app;plan=a.office.preview_team(a.project.get(),'Verilog yaz')
        # Exercise the actual modal window, not just a mocked return value.
        def cancel():
            for widget in self.root.winfo_children():
                if isinstance(widget,__import__('tkinter').Toplevel) and widget.title()=='Ekip planı':widget.destroy();return
            self.root.after(50,cancel)
        self.root.after(150,cancel);self.assertFalse(a.confirm_team(plan));self.assertEqual(a.office.tasks(a.project.get()),[])

    def test_themed_popup_click_keyboard_and_outside_dismissal(self):
        a=self.app;chosen=[];root=self.root
        m=a.popup([('First',lambda:chosen.append(1)),(None,None),('Second',lambda:chosen.append(2))]);root.update()
        self.assertIs(a.current_menu,m);self.assertTrue(m.window.overrideredirect());self.assertEqual(m.window.grab_current(),m.window)
        m.canvas.event_generate('<KeyPress-Down>');root.update();m.canvas.event_generate('<KeyPress-Down>');root.update();m.canvas.event_generate('<KeyPress-Return>');root.update()
        self.assertEqual(chosen,[2]);self.assertIsNone(a.current_menu)
        m=a.popup([('First',lambda:chosen.append(3))]);root.update();m.canvas.event_generate('<ButtonPress-1>',x=-5,y=-5,rootx=m.window.winfo_rootx()-5,rooty=m.window.winfo_rooty()-5);root.update();self.assertIsNone(a.current_menu);self.assertEqual(chosen,[2])
        m=a.popup([('First',lambda:chosen.append(4))]);root.update();m.canvas.event_generate('<ButtonPress-1>',x=15,y=a.px(18));root.update();self.assertEqual(chosen,[2,4]);self.assertIsNone(a.current_menu)
    def test_manager_ui_uses_approved_structured_actions(self):
        from unittest.mock import patch
        a=self.app;p=a.project.get();manager=next(x['id'] for x in a.office.agents(p) if x['role']=='Manager')
        values=[{'op':'Çalışan ekle'},{'role':'Geliştirici'}]
        with patch.object(a,'form',side_effect=values),patch.object(a,'confirm_change',return_value=False):a.manager_changes(manager)
        self.assertEqual(len(a.office.agents(p)),3)
        with patch.object(a,'form',side_effect=values),patch.object(a,'confirm_change',return_value=True):a.manager_changes(manager)
        self.assertEqual(len(a.office.agents(p)),4);self.assertEqual(sum(x['role']=='Developer' for x in a.office.agents(p)),1)
