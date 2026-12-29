"""Fixed-height, horizontally scrollable workbench tabs; no native notebook geometry."""
import tkinter as tk
from tkinter import font as tkfont


class TabHost(tk.Frame):
    """A small Notebook-compatible host with pinned pages and closable document tabs."""
    def __init__(self, parent, *, palette, family, scale, on_close, on_overflow):
        super().__init__(parent, bg=palette['bg'], bd=0, highlightthickness=0)
        self.colors=palette; self.scale=scale; self.close_handler=on_close; self.font=tkfont.Font(root=self,family=family,size=10)
        self.px=lambda n:max(1,round(n*scale)); self.height=self.px(40)
        self._items={}; self._order=[]; self._current=''; self._regions=[]
        strip=tk.Frame(self,bg=palette['strip'],height=self.height);strip.pack(fill='x');strip.pack_propagate(False);self.strip=strip
        controls=tk.Frame(strip,bg=palette['strip']);controls.pack(side='right',fill='y')
        for label,cmd in [('‹',lambda:self.scroll(-1)),('›',lambda:self.scroll(1)),('⋯',on_overflow)]:
            tk.Button(controls,text=label,command=cmd,bg=palette['strip'],fg=palette['muted'],activebackground=palette['hover'],activeforeground=palette['fg'],bd=0,highlightthickness=0,relief='flat',font=(family,12),width=2,padx=0,pady=0,takefocus=True).pack(side='left',fill='y')
        self.canvas=tk.Canvas(strip,bg=palette['strip'],height=self.height,highlightthickness=0,bd=0,width=1,takefocus=True);self.canvas.pack(side='left',fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda e:self.draw(ensure=True));self.canvas.bind('<Button-1>',self.click);self.canvas.bind('<MouseWheel>',lambda e:self.scroll(-1 if e.delta>0 else 1));self.canvas.bind('<Button-4>',lambda e:self.scroll(-1));self.canvas.bind('<Button-5>',lambda e:self.scroll(1));self.canvas.bind('<Left>',lambda e:self.cycle(-1));self.canvas.bind('<Right>',lambda e:self.cycle(1))
        tk.Frame(self,bg=palette['line'],height=1).pack(fill='x')
    def _id(self,tab):return str(tab)
    def add(self,child, text=None, pinned=False):
        key=self._id(child)
        if key not in self._items:
            self._items[key]={'widget':child,'text':text or key,'pinned':pinned};self._order.append(key)
        else:
            if text is not None:self._items[key]['text']=text
            if key not in self._order:self._order.append(key)
        if not self._current:self.select(child)
        else:self.draw()
    def select(self,tab=None):
        if tab is None:return self._current
        key=self._id(tab)
        if key not in self._order:raise ValueError('Sekme açık değil.')
        if self._current==key:self.draw(ensure=True);return
        if self._current in self._items:self._items[self._current]['widget'].pack_forget()
        self._current=key;self._items[key]['widget'].pack(fill='both',expand=True);self.draw(ensure=True)
        self.event_generate('<<NotebookTabChanged>>',when='tail')
    def tabs(self):return tuple(self._order)
    def hide(self,tab):
        key=self._id(tab)
        if key not in self._order:return
        index=self._order.index(key);self._order.remove(key)
        if self._current==key:
            self._items[key]['widget'].pack_forget();self._current=''
            if self._order:self.select(self._order[min(index,len(self._order)-1)])
        self.draw(ensure=True)
    def forget(self,tab):
        key=self._id(tab);self.hide(key);self._items.pop(key,None)
    def tab(self,tab,**kwargs):
        item=self._items[self._id(tab)]
        if 'text' in kwargs:item['text']=kwargs['text'];self.draw(ensure=True)
        return {'text':item['text']}
    def enable_traversal(self):pass
    def cycle(self,direction):
        if self._order and self._current in self._order:self.select(self._order[(self._order.index(self._current)+direction)%len(self._order)])
        return 'break'
    def scroll(self,direction):
        self.canvas.xview_scroll(direction,'pages');return 'break'
    def draw(self,ensure=False):
        c=self.canvas;p=self.colors;h=self.height;c.delete('all');self._regions=[];x=0
        for key in self._order:
            data=self._items[key];title=data['text'];close=not data['pinned'];avail=self.px(150 if close else 120)
            while len(title)>1 and self.font.measure(title)>avail:title=title[:-2]+'…'
            width=max(self.px(80),self.font.measure(title)+self.px(26+(22 if close else 0)))
            selected=key==self._current
            c.create_rectangle(x,0,x+width,h,outline='',fill=p['bg'] if selected else p['strip'])
            if selected:c.create_rectangle(x+self.px(8),h-self.px(3),x+width-self.px(8),h-1,fill=p['accent'],outline='')
            c.create_text(x+self.px(13),h/2,text=title,anchor='w',font=self.font,fill=p['fg'] if selected else p['muted'])
            if close:c.create_text(x+width-self.px(13),h/2,text='×',font=self.font,fill=p['muted'])
            self._regions.append((key,x,x+width,close));x+=width
        view=max(1,c.winfo_width());total=max(view,x);c.configure(scrollregion=(0,0,total,h),xscrollincrement=1)
        if ensure:
            for key,left,right,_ in self._regions:
                if key!=self._current:continue
                current=c.canvasx(0)
                if left<current:c.xview_moveto(max(0,left/total))
                elif right>current+view:c.xview_moveto(max(0,(right-view)/total))
                break
    def click(self,event):
        self.canvas.focus_set();x=self.canvas.canvasx(event.x)
        for key,left,right,close in self._regions:
            if left<=x<right:
                if close and x>=right-self.px(25):self.close_handler(key)
                else:self.select(key)
                break
