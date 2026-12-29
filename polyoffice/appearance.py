"""Small dependency-free Tk visual components, no native Windows popup menu."""
import math
import tkinter as tk
from tkinter import ttk, font as tkfont


def rounded(canvas, x1, y1, x2, y2, radius=8, **kwargs):
    r = max(0, min(radius, (x2-x1)/2, (y2-y1)/2))
    points = (x1+r,y1,x1+r,y1,x2-r,y1,x2-r,y1,x2,y1,x2,y1+r,x2,y1+r,
              x2,y2-r,x2,y2-r,x2,y2,x2-r,y2,x2-r,y2,x1+r,y2,x1+r,y2,
              x1,y2,x1,y2-r,x1,y2-r,x1,y1+r,x1,y1+r,x1,y1)
    return canvas.create_polygon(*points, smooth=True, splinesteps=18, **kwargs)


def install_buttons(root, style, px):
    """Nine-slice rounded backgrounds; retain ttk keyboard and disabled semantics."""
    images = []
    size = px(18); radius = px(6)
    def image(fill, border):
        out = tk.PhotoImage(master=root,width=size,height=size)
        for y in range(size):
            for x in range(size):
                dx=max(radius-x-.5, x+.5-(size-radius), 0)
                dy=max(radius-y-.5, y+.5-(size-radius), 0)
                distance=math.hypot(dx,dy)
                if distance<=radius:
                    edge=distance>radius-px(1) or min(x,y,size-1-x,size-1-y)<px(1)
                    out.put(border if edge else fill,(x,y))
        images.append(out); return out
    for prefix, colors in [('Soft',('#303236','#3e4146','#27292c','#242527','#404247')),
                            ('Primary',('#e9e9eb','#ffffff','#c8cbce','#56585b','#e9e9eb'))]:
        normal,hover,pressed,disabled,border = colors
        element=prefix+'.button.surface'
        style.element_create(element,'image',image(normal,border),('disabled',image(disabled,disabled)),
                             ('pressed',image(pressed,pressed)),('active',image(hover,hover)),
                             border=radius+1,sticky='nsew')
        name='Accent.TButton' if prefix=='Primary' else 'TButton'
        style.layout(name,[(element,{'sticky':'nsew','children':[('Button.padding',{'sticky':'nsew','children':[('Button.label',{'sticky':'nsew'})]})]})])
    root._rounded_button_images=images


class DarkMenu:
    """Theme-owned popup with keyboard navigation and dismissal outside its bounds."""
    def __init__(self, root, entries, *, x, y, palette, family, px, on_close=None):
        self.root=root;self.entries=list(entries);self.on_close=on_close;self.closed=False
        self.px=px;self.palette=palette;self.active=None;self.rows=[]
        self.window=tk.Toplevel(root,bg=palette['shadow'],takefocus=True)
        self.window.withdraw();self.window.overrideredirect(True);self.window.transient(root)
        self.font=tkfont.Font(root=root,family=family,size=10)
        width=max(px(200),max((self.font.measure(name)+px(40) for name,fn in entries if name),default=px(200)))
        height=px(12)+sum(px(9) if name is None else px(33) for name,_ in entries)
        self.width=width;self.height=height
        c=self.canvas=tk.Canvas(self.window,bg=palette['shadow'],highlightthickness=0,bd=0,width=width,height=height,takefocus=True)
        c.pack(fill='both',expand=True)
        rounded(c,1,1,width-1,height-1,px(9),fill=palette['surface'],outline=palette['border'])
        yy=px(6)
        for idx,(name,fn) in enumerate(entries):
            if name is None:
                c.create_line(px(12),yy+px(4),width-px(12),yy+px(4),fill=palette['border']); yy+=px(9);continue
            self.rows.append((idx,yy,yy+px(33))); yy+=px(33)
        self.paint()
        # Clamp to the application's visible screen; no offscreen bottom menus.
        x=max(0,min(int(x),root.winfo_screenwidth()-width-2));y=max(0,min(int(y),root.winfo_screenheight()-height-2))
        self.window.geometry(f'{width}x{height}+{x}+{y}')
        c.bind('<Motion>',self.motion);c.bind('<Leave>',lambda e:self.set_active(None));c.bind('<ButtonPress-1>',self.click)
        c.bind('<ButtonPress-3>',lambda e:self.close());self.window.bind('<Escape>',lambda e:self.close())
        c.bind('<Up>',lambda e:self.navigate(-1));c.bind('<Down>',lambda e:self.navigate(1));c.bind('<Return>',lambda e:self.invoke(self.active));c.bind('<space>',lambda e:self.invoke(self.active))
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        self.window.deiconify();self.window.lift();self.window.update_idletasks();self.window.grab_set();c.focus_force()
        self.window.bind('<ButtonPress-1>',self.outside_click,add='+')

    def outside_click(self,e):
        if self.closed:return
        x=e.x_root-self.window.winfo_rootx();y=e.y_root-self.window.winfo_rooty()
        if not 0<=x<self.width or not 0<=y<self.height:self.close()

    def paint(self):
        c=self.canvas;c.delete('rows');p=self.palette
        for idx,top,bottom in self.rows:
            name,_=self.entries[idx]
            if idx==self.active:rounded(c,self.px(5),top+1,self.width-self.px(5),bottom-1,self.px(6),fill=p['hover'],outline='',tags='rows')
            c.create_text(self.px(15),(top+bottom)/2,anchor='w',text=name,font=self.font,fill=p['danger'] if name=='Arşivle' else p['fg'],tags='rows')

    def set_active(self,idx):
        if idx!=self.active:self.active=idx;self.paint()

    def at(self,y):return next((i for i,a,b in self.rows if a<=y<b),None)
    def motion(self,e):self.set_active(self.at(e.y))
    def click(self,e):
        if not 0<=e.x<self.width or not 0<=e.y<self.height:self.close();return
        self.invoke(self.at(e.y))
    def navigate(self,direction):
        ids=[i for i,_,_ in self.rows]
        if ids:self.set_active(ids[(ids.index(self.active)+direction)%len(ids)] if self.active in ids else ids[0 if direction>0 else -1])
        return 'break'
    def invoke(self,index):
        if index is None:return 'break'
        fn=self.entries[index][1];self.close()
        if fn:fn()
        return 'break'
    def close(self):
        if self.closed:return 'break'
        self.closed=True
        try:self.window.grab_release()
        except tk.TclError:pass
        self.window.destroy()
        if self.on_close:self.on_close()
        return 'break'


class PaletteItem(tk.Canvas):
    """Rounded, keyboard-focusable drag source. Drag handlers live in the office."""
    def __init__(self,parent,text,*,family,px,pady=7):
        self.px=px;self.label_text=text;self.padding=pady;self.hover=False;self.focused=False
        self.font=tkfont.Font(root=parent,family=family,size=9)
        super().__init__(parent,bg=parent.cget('bg'),width=1,height=1,bd=0,highlightthickness=0,takefocus=True,cursor='hand2')
        self.bind('<Configure>',lambda e:self.paint());self.bind('<Enter>',lambda e:self.set_hover(True));self.bind('<Leave>',lambda e:self.set_hover(False))
        self.bind('<FocusIn>',lambda e:self.set_focus(True));self.bind('<FocusOut>',lambda e:self.set_focus(False))
        self.update_label(text,pady)
    def update_label(self,text,pady):
        self.label_text=text;self.padding=pady
        h=self.font.metrics('linespace')+2*self.px(pady)
        if int(self.cget('height'))!=h:self.configure(height=h)
        self.paint()
    def set_hover(self,value):self.hover=value;self.paint()
    def set_focus(self,value):self.focused=value;self.paint()
    def paint(self):
        self.delete('all');w=self.winfo_width();h=self.winfo_height()
        if w<6 or h<6:return
        rounded(self,1,1,w-1,h-1,self.px(7),fill='#40444a' if self.hover else '#2d3035',outline='#93cdbc' if self.focused else '#383c42')
        self.create_text(self.px(8),h/2,text=self.label_text,anchor='w',font=self.font,fill='#f1f1f2')


class SendButton(tk.Canvas):
    """A real round send action, with vector arrow, hover and keyboard focus."""
    def __init__(self,parent,command,*,px):
        self.px=px;self.command=command;self.hover=False;self.pressed=False;self.focused=False;self.enabled=True
        size=px(36)
        super().__init__(parent,bg=parent.cget('bg'),width=size,height=size,bd=0,highlightthickness=0,takefocus=True,cursor='hand2')
        self.bind('<Configure>',lambda e:self.paint());self.bind('<Enter>',lambda e:self._hover(True));self.bind('<Leave>',lambda e:self._hover(False))
        self.bind('<FocusIn>',lambda e:self._focus(True));self.bind('<FocusOut>',lambda e:self._focus(False))
        self.bind('<ButtonPress-1>',self._down);self.bind('<ButtonRelease-1>',self._up)
        self.bind('<Return>',self._key);self.bind('<space>',self._key)
    def _hover(self,value):self.hover=value;self.paint()
    def _focus(self,value):self.focused=value;self.paint()
    def _down(self,e):
        if self.enabled:self.focus_set();self.pressed=True;self.paint()
    def _up(self,e):
        was=self.pressed;self.pressed=False;self.paint()
        if was and 0<=e.x<self.winfo_width() and 0<=e.y<self.winfo_height():self.invoke()
    def _key(self,e):self.invoke();return 'break'
    def set_enabled(self,value):
        value=bool(value)
        if value!=self.enabled:
            self.enabled=value;self.pressed=False;self.configure(cursor='hand2' if value else 'arrow');self.paint()
    def invoke(self):
        if self.enabled:self.command()
    def paint(self):
        self.delete('all');w=self.winfo_width();h=self.winfo_height()
        if min(w,h)<8:return
        cx=w/2;cy=h/2;r=min(w,h)/2-self.px(3)
        fill='#64676c' if not self.enabled else '#c6d9d2' if self.pressed else '#ffffff' if self.hover else '#e8f0ed'
        if self.focused:self.create_oval(cx-r-1,cy-r-1,cx+r+1,cy+r+1,outline='#93cdbc',width=self.px(2))
        self.create_oval(cx-r,cy-r,cx+r,cy+r,fill=fill,outline='')
        color='#303337' if not self.enabled else '#202624';a=self.px(6);b=self.px(8)
        self.create_line(cx,cy+b,cx,cy-b,fill=color,width=self.px(2),capstyle='round')
        self.create_line(cx-a,cy-b+a,cx,cy-b,cx+a,cy-b+a,fill=color,width=self.px(2),capstyle='round',joinstyle='round')


class ComposerSurface(tk.Frame):
    """Inset content above a custom rounded surface; no native bevels."""
    def __init__(self,parent,*,outer,inner,border,px):
        super().__init__(parent,bg=outer,bd=0,highlightthickness=0)
        self.px=px;self.surface=tk.Canvas(self,bg=outer,bd=0,highlightthickness=0)
        self.surface.place(x=0,y=0,relwidth=1,relheight=1)
        self.content=tk.Frame(self,bg=inner,bd=0,highlightthickness=0)
        self.content.pack(fill='both',expand=True,padx=px(12),pady=px(5))
        def redraw(e=None):
            c=self.surface;c.delete('all');w=c.winfo_width();h=c.winfo_height()
            if w>8 and h>8:rounded(c,1,1,w-1,h-1,px(16),fill=inner,outline=border)
        self.surface.bind('<Configure>',redraw)
