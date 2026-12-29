"""Geometry invariants without a display. No phantom left-edge branches."""
import itertools
import unittest
from polyoffice.blueprint import layout


def agent(i,role,dept):return {'id':str(i),'role':role,'department':dept}


class BlueprintTests(unittest.TestCase):
    def fixture(self,counts):
        out=[agent('p','Prompt Architect','Yönetim'),agent('m','Manager','Yönetim')]
        for g,n in enumerate(counts):
            out.extend(agent(f'{g}/{i}','Developer',f'Department {g}') for i in range(n))
        return out+[agent('o','Observer','Danışmanlık')]
    def assert_valid(self,diagram):
        boxes={a['id']:b for a,b in diagram.cards};c=diagram.width/2
        for x1,y1,x2,y2 in boxes.values():self.assertTrue(0<=x1<x2<=diagram.width and 0<=y1<y2<=diagram.height)
        for a,b in itertools.combinations(boxes.values(),2):self.assertTrue(a[2]<=b[0] or b[2]<=a[0] or a[3]<=b[1] or b[3]<=a[1])
        for edge in diagram.edges:
            points=list(zip(edge[::2],edge[1::2]));self.assertTrue(all(0<=x<=diagram.width and 0<=y<=diagram.height for x,y in points))
            for (x1,y1),(x2,y2) in zip(points,points[1:]):
                self.assertTrue(x1==x2 or y1==y2)
                for l,t,r,b in boxes.values():
                    if x1==x2:self.assertFalse(l<x1<r and max(min(y1,y2),t)<min(max(y1,y2),b))
                    else:self.assertFalse(t<y1<b and max(min(x1,x2),l)<min(max(x1,x2),r))
        for a,box in diagram.cards:
            x=(box[0]+box[2])/2
            if a['role']=='Developer' and diagram.primary:self.assertIn((x,box[1]),diagram.ports)
            if a['role']=='Observer':self.assertNotIn((x,box[1]),diagram.ports);self.assertNotIn((x,box[3]),diagram.ports)
        if diagram.primary and any(a['role']=='Developer' for a,_ in diagram.cards):
            m=boxes[diagram.primary];self.assertIn((c,m[3]),diagram.ports)
            self.assertIn((c,m[3],c,diagram.junctions[-1][1]),diagram.edges)
            self.assertTrue(all(x==c for x,_ in diagram.junctions))
    def test_grid_many_sizes_and_department_counts(self):
        for scale,width,counts in itertools.product((1,1.25,1.5,2), (240,370,600,1000), ((1,),(1,2,2),(3,5,1),(10,1,9),())):
            with self.subTest(scale=scale,width=width,counts=counts):self.assert_valid(layout(self.fixture(counts),width,480,scale))
    def test_no_primary_no_fake_connections(self):
        a=[x for x in self.fixture((2,3)) if x['role']!='Manager'];d=layout(a,600)
        self.assertIsNone(d.primary);self.assertEqual(d.edges,[]);self.assertEqual(d.ports,[]);self.assert_valid(d)
    def test_additional_manager_is_not_falsely_connected(self):
        a=self.fixture((1,2));a.insert(2,agent('m2','Manager','Yönetim'));d=layout(a,720)
        self.assertEqual(d.primary,'m');self.assert_valid(d);box=next(b for a,b in d.cards if a['id']=='m2');self.assertNotIn(((box[0]+box[2])/2,box[1]),d.ports)
    def test_empty_diagram(self):
        d=layout([],100,300);self.assertEqual(d.cards,[]);self.assertEqual(d.edges,[]);self.assertGreaterEqual(d.height,300)
